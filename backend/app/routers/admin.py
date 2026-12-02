"""Private dashboard data. Only accounts listed in the ADMIN_EMAILS setting may read it.

It shows only two numbers (total sign-ups and people active in the last 7 days) plus
the feedback list. On purpose, nothing says *when* people signed up, and feature-use
counts aren't shown. The underlying activity events and timestamps are still stored,
so more views can be added later.
"""

import datetime as dt
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select

from ..deps import CurrentUser, DbSession
from ..models import Feedback, User
from ..schemas import AdminStats, FeedbackOut
from ..services import activity

router = APIRouter(prefix="/api/admin", tags=["admin"])


def require_admin(user: CurrentUser) -> User:
    if not activity.is_admin(user):
        # 404, not 403: don't advertise that an admin area exists.
        raise HTTPException(status_code=404, detail="Not found")
    return user


AdminUser = Annotated[User, Depends(require_admin)]


@router.get("/stats", response_model=AdminStats)
def stats(db: DbSession, admin: AdminUser):
    now = dt.datetime.now(dt.UTC)
    week_ago = now - dt.timedelta(days=7)

    def count(stmt) -> int:
        return db.scalar(stmt) or 0

    feedback = db.execute(
        select(Feedback, User.email)
        .join(User, User.id == Feedback.user_id)
        .order_by(Feedback.id.desc())
    ).all()

    return AdminStats(
        total_users=count(select(func.count()).select_from(User)),
        active_users_7d=count(
            select(func.count()).select_from(User).where(User.last_seen_at >= week_ago)
        ),
        feedback_count=len(feedback),
        feedback=[
            FeedbackOut(
                id=f.id,
                rating=f.rating,
                message=f.message,
                contact_ok=f.contact_ok,
                source=f.source,
                email=email,
            )
            for f, email in feedback
        ],
        tracking_note=(
            "Activity is tracked on the website only, not the iPhone app. The sign-up total "
            "includes every account."
        ),
    )
