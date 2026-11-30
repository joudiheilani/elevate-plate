"""Private dashboard data. Only accounts listed in the ADMIN_EMAILS setting may read it."""

import datetime as dt
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import distinct, func, select

from ..deps import CurrentUser, DbSession
from ..models import Feedback, UsageEvent, User
from ..schemas import AdminStats, DailyCount, FeedbackOut
from ..services import activity

router = APIRouter(prefix="/api/admin", tags=["admin"])


def require_admin(user: CurrentUser) -> User:
    if not activity.is_admin(user):
        # 404, not 403: don't advertise that an admin area exists.
        raise HTTPException(status_code=404, detail="Not found")
    return user


AdminUser = Annotated[User, Depends(require_admin)]


def _by_day(rows, start: dt.date, days: int) -> list[DailyCount]:
    counts = {
        (r[0] if isinstance(r[0], dt.date) else dt.date.fromisoformat(str(r[0]))): r[1]
        for r in rows
    }
    return [
        DailyCount(
            day=start + dt.timedelta(days=i), count=counts.get(start + dt.timedelta(days=i), 0)
        )
        for i in range(days)
    ]


@router.get("/stats", response_model=AdminStats)
def stats(db: DbSession, admin: AdminUser):
    now = dt.datetime.now(dt.UTC)
    week_ago, month_ago = now - dt.timedelta(days=7), now - dt.timedelta(days=30)
    start = (now - dt.timedelta(days=29)).date()

    def count(stmt) -> int:
        return db.scalar(stmt) or 0

    def events(kind: str) -> int:
        return count(select(func.count()).select_from(UsageEvent).where(UsageEvent.kind == kind))

    signups = db.execute(
        select(func.date(User.created_at), func.count())
        .where(User.created_at >= dt.datetime.combine(start, dt.time(), dt.UTC))
        .group_by(func.date(User.created_at))
    ).all()
    active = db.execute(
        select(func.date(UsageEvent.created_at), func.count(distinct(UsageEvent.user_id)))
        .where(UsageEvent.created_at >= dt.datetime.combine(start, dt.time(), dt.UTC))
        .group_by(func.date(UsageEvent.created_at))
    ).all()
    feedback = db.execute(
        select(Feedback, User.email)
        .join(User, User.id == Feedback.user_id)
        .order_by(Feedback.id.desc())
    ).all()
    ratings = [f.rating for f, _ in feedback if f.rating]

    return AdminStats(
        total_users=count(select(func.count()).select_from(User)),
        new_users_7d=count(
            select(func.count()).select_from(User).where(User.created_at >= week_ago)
        ),
        active_users_7d=count(
            select(func.count()).select_from(User).where(User.last_seen_at >= week_ago)
        ),
        active_users_30d=count(
            select(func.count()).select_from(User).where(User.last_seen_at >= month_ago)
        ),
        generator_users=count(
            select(func.count(distinct(UsageEvent.user_id))).where(
                UsageEvent.kind == activity.GENERATE
            )
        ),
        generations=events(activity.GENERATE),
        plans_saved=events(activity.APPLY_PLAN),
        recipes_created=events(activity.RECIPE_CREATE),
        recipes_added_from_collection=events(activity.CATALOG_ADD),
        dining_out_marked=events(activity.DINING_OUT),
        signups_by_day=_by_day(signups, start, 30),
        active_by_day=_by_day(active, start, 30),
        feedback_count=len(feedback),
        average_rating=round(sum(ratings) / len(ratings), 1) if ratings else None,
        feedback=[
            FeedbackOut(
                id=f.id,
                rating=f.rating,
                message=f.message,
                contact_ok=f.contact_ok,
                source=f.source,
                created_at=f.created_at,
                email=email,
            )
            for f, email in feedback
        ],
        tracking_note=(
            "Activity is tracked on the website only (not the iPhone app) and started when this "
            "dashboard was added, so older activity isn't counted. Sign-up counts include everyone."
        ),
    )
