from fastapi import APIRouter, HTTPException, Request, status

from ..deps import CurrentUser, DbSession
from ..models import Feedback
from ..schemas import FeedbackIn
from ..services import activity

router = APIRouter(prefix="/api/feedback", tags=["feedback"])


@router.post("", status_code=status.HTTP_201_CREATED)
def send_feedback(payload: FeedbackIn, request: Request, db: DbSession, user: CurrentUser):
    """Save feedback for the developer. It's private: only admins can read it."""
    if payload.rating is None and not payload.message:
        raise HTTPException(status_code=422, detail="Pick a rating or write a few words.")
    db.add(
        Feedback(
            user_id=user.id,
            rating=payload.rating,
            message=payload.message,
            contact_ok=payload.contact_ok,
            source=payload.source,
        )
    )
    activity.record(db, request, user, activity.FEEDBACK)
    db.commit()
    return {"message": "Thanks for the feedback!"}
