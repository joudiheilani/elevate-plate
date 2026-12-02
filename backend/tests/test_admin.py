import pytest
from sqlalchemy.orm import Session

from backend.app.models import Feedback, UsageEvent

from .test_generator import generate

ADMIN = "owner@example.com"
NATIVE = {"Origin": "capacitor://localhost"}


@pytest.fixture
def admin(sign_up, monkeypatch):
    monkeypatch.setenv("ADMIN_EMAILS", f"someone@else.com, {ADMIN.upper()}")
    return sign_up(ADMIN, "correct horse battery")


def test_only_admins_see_the_dashboard(admin, client, anon):
    assert admin.get("/api/auth/me").json()["is_admin"] is True
    assert client.get("/api/auth/me").json()["is_admin"] is False
    assert admin.get("/api/admin/stats").status_code == 200
    assert client.get("/api/admin/stats").status_code == 404  # looks like it doesn't exist
    assert anon.get("/api/admin/stats").status_code == 401


def test_nobody_is_admin_without_the_setting(client, monkeypatch):
    monkeypatch.delenv("ADMIN_EMAILS", raising=False)
    assert client.get("/api/admin/stats").status_code == 404


def test_counts_signups_activity_and_generator_use(admin, sign_up, db_engine):
    bob = sign_up("bob@example.com")
    generate(bob)
    generate(bob)
    plan = generate(bob)
    meals = [
        {"day": m["day"], "meal_type": m["meal_type"], "recipe_name": m["recipe"]["name"]}
        for m in plan["meals"][:3]
    ]
    bob.post("/api/generator/apply", json={"meals": meals})
    bob.post("/api/catalog/add", json={"name": "Chana Masala"})
    bob.post("/api/recipes", json={"name": "Toast", "servings": 1})

    stats = admin.get("/api/admin/stats").json()
    assert stats["total_users"] == 2
    assert stats["active_users_7d"] == 2
    # Feature use is still recorded, just not shown on the dashboard.
    for hidden in ("generations", "generator_users", "plans_saved", "active_users_30d"):
        assert hidden not in stats
    with Session(db_engine) as db:
        kinds = [e.kind for e in db.query(UsageEvent)]
    assert kinds.count("generate") == 3 and kinds.count("apply_plan") == 1
    assert kinds.count("catalog_add") == 1 and kinds.count("recipe_create") == 1
    # Nothing reveals when people signed up or were active.
    for hidden in ("signups_by_day", "active_by_day", "new_users_7d"):
        assert hidden not in stats


def test_iphone_app_requests_are_not_tracked(admin, anon, db_engine):
    r = anon.post(
        "/api/auth/signup",
        json={"email": "phone@example.com", "password": "correct horse battery"},
        headers=NATIVE,
    )
    token = r.json()["token"]
    headers = {**NATIVE, "Authorization": f"Bearer {token}"}
    anon.post(
        "/api/generator",
        json={"start": "2026-10-12", "weekly_budget": 100, "meals": ["dinner"]},
        headers=headers,
    )
    with Session(db_engine) as db:
        assert (
            db.query(UsageEvent).filter(UsageEvent.user_id == r.json()["user"]["id"]).count() == 0
        )
    stats = admin.get("/api/admin/stats").json()
    assert stats["total_users"] == 2  # sign-ups still count
    assert stats["active_users_7d"] == 1  # only the admin (web); the phone user isn't tracked


def test_feedback_is_anonymous_and_private_to_admins(admin, client, db_engine):
    assert client.post("/api/feedback", json={}).status_code == 422
    assert client.post("/api/feedback", json={"rating": 6}).status_code == 422
    sent = client.post(
        "/api/feedback", json={"rating": 4, "message": "Love the planner", "source": "survey"}
    )
    assert sent.status_code == 201
    client.post("/api/feedback", json={"rating": 2})
    assert client.get("/api/admin/stats").status_code == 404
    stats = admin.get("/api/admin/stats").json()
    assert stats["feedback_count"] == 2
    newest, oldest = stats["feedback"]
    assert set(oldest) == {"id", "rating", "message", "source"}  # no email, no account
    assert oldest["message"] == "Love the planner" and oldest["source"] == "survey"
    assert newest["rating"] == 2
    with Session(db_engine) as db:
        assert all(f.user_id is None for f in db.query(Feedback))
        kinds = [e.kind for e in db.query(UsageEvent)]
    assert "feedback" not in kinds  # sending it isn't logged either


def test_deleting_an_account_removes_its_activity(admin, client, db_engine):
    client.post("/api/feedback", json={"rating": 5})
    user_id = client.get("/api/auth/me").json()["id"]
    client.request("DELETE", "/api/auth/account", json={"password": "correct horse battery"})
    stats = admin.get("/api/admin/stats").json()
    assert stats["total_users"] == 1
    assert stats["feedback_count"] == 1  # anonymous feedback isn't tied to the account
    with Session(db_engine) as db:
        assert db.query(UsageEvent).filter(UsageEvent.user_id == user_id).count() == 0


def test_migration_anonymizes_old_feedback(tmp_path):
    from sqlalchemy import create_engine, text

    from backend.app.migrations import migrate

    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY)"))
        conn.execute(
            text(
                "CREATE TABLE feedback (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL "
                "REFERENCES users(id), rating INTEGER, message TEXT, contact_ok BOOLEAN, "
                "source VARCHAR(20), created_at DATETIME)"
            )
        )
        conn.execute(text("CREATE INDEX ix_feedback_user_id ON feedback (user_id)"))
        conn.execute(text("INSERT INTO users (id) VALUES (7)"))
        conn.execute(
            text("INSERT INTO feedback VALUES (1, 7, 5, 'Great', 1, 'menu', '2026-11-30')")
        )
    migrate(engine)
    migrate(engine)  # running it twice is harmless
    with engine.connect() as conn:
        row = conn.execute(text("SELECT user_id, contact_ok, message FROM feedback")).one()
    assert row == (None, 0, "Great")
