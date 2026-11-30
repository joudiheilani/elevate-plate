import datetime as dt
import re

import pytest
from sqlalchemy import update
from sqlalchemy.orm import Session

from backend.app.models import PasswordReset
from backend.app.services import mailer

EMAIL = "alice@example.com"
OLD = "correct horse battery"
NEW = "a brand new password"


@pytest.fixture
def outbox(monkeypatch):
    """Capture emails instead of sending them."""
    sent = []
    monkeypatch.setenv("SMTP_USER", "elevate@example.com")
    monkeypatch.setenv("SMTP_PASSWORD", "app-password")
    monkeypatch.setattr(mailer, "send_email", lambda to, subject, text: sent.append((to, text)))
    return sent


def code_from(outbox):
    return re.search(r"\b(\d{6})\b", outbox[-1][1]).group(1)


def test_reset_flow_signs_in_and_signs_out_other_devices(sign_up, anon, outbox):
    alice = sign_up(EMAIL, OLD)
    assert (
        anon.post("/api/auth/forgot-password", json={"email": "Alice@Example.com "}).status_code
        == 200
    )
    assert outbox[0][0] == EMAIL
    code = code_from(outbox)

    response = anon.post(
        "/api/auth/reset-password", json={"email": EMAIL, "code": code, "password": NEW}
    )
    assert response.status_code == 200, response.text
    assert response.json()["user"]["email"] == EMAIL

    assert alice.get("/api/auth/me").status_code == 401  # old session signed out
    assert anon.post("/api/auth/login", json={"email": EMAIL, "password": OLD}).status_code == 401
    assert anon.post("/api/auth/login", json={"email": EMAIL, "password": NEW}).status_code == 200
    # The code only works once.
    again = anon.post(
        "/api/auth/reset-password", json={"email": EMAIL, "code": code, "password": OLD}
    )
    assert again.status_code == 400


def test_unknown_email_looks_the_same(anon, outbox):
    response = anon.post("/api/auth/forgot-password", json={"email": "nobody@example.com"})
    assert response.status_code == 200
    assert "If an account exists" in response.json()["message"]
    assert outbox == []


def test_wrong_codes_lock_after_five_tries(sign_up, anon, outbox):
    sign_up(EMAIL, OLD)
    anon.post("/api/auth/forgot-password", json={"email": EMAIL})
    code = code_from(outbox)
    wrong = f"{(int(code) + 1) % 1_000_000:06d}"
    for _ in range(5):
        r = anon.post(
            "/api/auth/reset-password", json={"email": EMAIL, "code": wrong, "password": NEW}
        )
        assert r.status_code == 400
    # Even the right code is refused now.
    r = anon.post("/api/auth/reset-password", json={"email": EMAIL, "code": code, "password": NEW})
    assert r.status_code == 400


def test_expired_code_is_refused(sign_up, anon, outbox, db_engine):
    sign_up(EMAIL, OLD)
    anon.post("/api/auth/forgot-password", json={"email": EMAIL})
    with Session(db_engine) as db:
        past = dt.datetime.now(dt.UTC) - dt.timedelta(minutes=1)
        db.execute(update(PasswordReset).values(expires_at=past))
        db.commit()
    r = anon.post(
        "/api/auth/reset-password",
        json={"email": EMAIL, "code": code_from(outbox), "password": NEW},
    )
    assert r.status_code == 400


def test_codes_are_not_resent_within_a_minute(sign_up, anon, outbox):
    sign_up(EMAIL, OLD)
    anon.post("/api/auth/forgot-password", json={"email": EMAIL})
    anon.post("/api/auth/forgot-password", json={"email": EMAIL})
    assert len(outbox) == 1


def test_validation(anon, outbox):
    bad_code = anon.post(
        "/api/auth/reset-password", json={"email": EMAIL, "code": "12ab", "password": NEW}
    )
    assert bad_code.status_code == 422
    short = anon.post(
        "/api/auth/reset-password", json={"email": EMAIL, "code": "123456", "password": "short"}
    )
    assert short.status_code == 422


def test_not_configured_says_so(anon, monkeypatch):
    monkeypatch.delenv("SMTP_USER", raising=False)
    monkeypatch.delenv("SMTP_PASSWORD", raising=False)
    r = anon.post("/api/auth/forgot-password", json={"email": EMAIL})
    assert r.status_code == 503


def test_deleting_the_account_removes_reset_codes(sign_up, anon, outbox, db_engine):
    alice = sign_up(EMAIL, OLD)
    anon.post("/api/auth/forgot-password", json={"email": EMAIL})
    assert alice.request("DELETE", "/api/auth/account", json={"password": OLD}).status_code == 204
    with Session(db_engine) as db:
        assert db.query(PasswordReset).count() == 0
