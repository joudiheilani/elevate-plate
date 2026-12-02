from fastapi import APIRouter, HTTPException, status

from ..deps import CurrentUser, DbSession
from ..models import Feedback
from ..schemas import FeedbackIn

router = APIRouter(prefix="/api/feedback", tags=["feedback"])


@router.post("", status_code=status.HTTP_201_CREATED)
def send_feedback(payload: FeedbackIn, db: DbSession, user: CurrentUser):
    """Save anonymous feedback for the developer; only admins can read it.

    Sign-in is required (to keep out spam), but nothing about the account is stored with
    the feedback, and no activity event is logged for it (its timing could identify who
    sent it).
    """
    if payload.rating is None and not payload.message:
        raise HTTPException(status_code=422, detail="Pick a rating or write a few words.")
    db.add(Feedback(rating=payload.rating, message=payload.message, source=payload.source))
    db.commit()
    return {"message": "Thanks for the feedback!"}
