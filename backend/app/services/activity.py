"""Usage tracking for the private admin dashboard.

Only the website is tracked. Requests from the iPhone app (Capacitor sends an
`Origin: capacitor://localhost` header) are skipped, because the App Store privacy
answers say the app doesn't collect usage data. Change those answers in App Store
Connect before tracking iPhone users too.

What's stored is minimal: which account did what (a short event name) and when, plus
each account's last-active time. No page views, devices or IP addresses.
"""

import datetime as dt
import os

from fastapi import Request
from sqlalchemy.orm import Session

from ..models import UsageEvent, User

# Event names (kept short and stable; the dashboard counts them).
SIGNUP = "signup"
LOGIN = "login"
GENERATE = "generate"  # previewed a generated week
APPLY_PLAN = "apply_plan"  # saved a generated week to the planner
RECIPE_CREATE = "recipe_create"
CATALOG_ADD = "catalog_add"
DINING_OUT = "dining_out"
FEEDBACK = "feedback"
ACTIVE = "active"  # used the site (logged at most once per LAST_SEEN_EVERY)

# Update an account's last-active time at most this often (one write per window).
LAST_SEEN_EVERY = dt.timedelta(minutes=15)
_NATIVE_ORIGINS = ("capacitor://", "ionic://")


def is_native(request: Request | None) -> bool:
    """True for requests from the iPhone app."""
    if request is None:
        return False
    origin = request.headers.get("origin", "")
    return origin.startswith(_NATIVE_ORIGINS)


def record(db: Session, request: Request | None, user: User, kind: str) -> None:
    """Log one event for the dashboard (web only). The caller commits."""
    if is_native(request):
        return
    db.add(UsageEvent(user_id=user.id, kind=kind, created_at=dt.datetime.now(dt.UTC)))


def touch(db: Session, request: Request, user: User) -> None:
    """Remember when a (web) user was last active, throttled to one write per window."""
    if is_native(request):
        return
    now = dt.datetime.now(dt.UTC)
    seen = user.last_seen_at
    if seen is not None and seen.tzinfo is None:
        seen = seen.replace(tzinfo=dt.UTC)
    if seen is None or now - seen > LAST_SEEN_EVERY:
        user.last_seen_at = now
        db.add(UsageEvent(user_id=user.id, kind=ACTIVE, created_at=now))
        db.commit()


def admin_emails() -> set[str]:
    """Accounts allowed to see the admin dashboard, from the ADMIN_EMAILS setting."""
    raw = os.getenv("ADMIN_EMAILS", "")
    return {email.strip().lower() for email in raw.split(",") if email.strip()}


def is_admin(user: User) -> bool:
    return user.email.lower() in admin_emails()
