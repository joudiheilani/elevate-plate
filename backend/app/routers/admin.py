"""Private dashboard data. Only accounts listed in the ADMIN_EMAILS setting may read it.

For now it shows only two numbers: total sign-ups and people active in the last 7 days.
Feedback, feature use and anything about *when* people signed up are stored but not shown
yet, so they can be added back later.
"""

import datetime as dt
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select

from ..deps import CurrentUser, DbSession
from ..models import User
from ..schemas import AdminStats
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

    return AdminStats(
        total_users=count(select(func.count()).select_from(User)),
        active_users_7d=count(
            select(func.count()).select_from(User).where(User.last_seen_at >= week_ago)
        ),
    )
