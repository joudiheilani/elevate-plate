import pytest

from backend.app.models import UsageEvent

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


def test_counts_signups_activity_and_generator_use(admin, sign_up):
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
    assert stats["generator_users"] == 1 and stats["generations"] == 3
    assert stats["plans_saved"] == 1
    assert stats["recipes_added_from_collection"] == 1 and stats["recipes_created"] == 1
    # Nothing reveals when people signed up or were active.
    for hidden in ("signups_by_day", "active_by_day", "new_users_7d"):
        assert hidden not in stats


def test_iphone_app_requests_are_not_tracked(admin, anon, db_engine):
    from sqlalchemy.orm import Session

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
    assert stats["generations"] == 0


def test_feedback_is_private_to_admins(admin, client):
    assert client.post("/api/feedback", json={}).status_code == 422
    assert client.post("/api/feedback", json={"rating": 6}).status_code == 422
    sent = client.post(
        "/api/feedback",
        json={"rating": 4, "message": "Love the planner", "contact_ok": True, "source": "survey"},
    )
    assert sent.status_code == 201
    client.post("/api/feedback", json={"rating": 2})
    stats = admin.get("/api/admin/stats").json()
    assert stats["feedback_count"] == 2 and stats["average_rating"] == 3.0
    newest, oldest = stats["feedback"]
    assert oldest["message"] == "Love the planner" and oldest["email"] == "alice@example.com"
    assert oldest["contact_ok"] is True and oldest["source"] == "survey"
    assert newest["rating"] == 2
    assert "created_at" not in newest


def test_deleting_an_account_removes_its_activity_and_feedback(admin, client):
    client.post("/api/feedback", json={"rating": 5})
    client.request("DELETE", "/api/auth/account", json={"password": "correct horse battery"})
    stats = admin.get("/api/admin/stats").json()
    assert stats["total_users"] == 1 and stats["feedback_count"] == 0
