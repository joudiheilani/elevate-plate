import datetime as dt
import hmac
import logging
import os

from fastapi import APIRouter, HTTPException, Request, Response, status
from sqlalchemy import delete, func, select

from ..deps import CurrentUser, DbSession
from ..migrations import claim_unowned_rows
from ..models import (
    AuthToken,
    DiningOut,
    Feedback,
    FoodRestriction,
    GroceryItem,
    Ingredient,
    MealPlanEntry,
    PantryItem,
    PasswordReset,
    Profile,
    Recipe,
    UsageEvent,
    User,
)
from ..schemas import (
    AuthOut,
    DeleteAccountIn,
    ForgotPasswordIn,
    LoginIn,
    ResetPasswordIn,
    SignupIn,
    UserOut,
)
from ..seed import seed_for_user
from ..services import activity, mailer
from ..services.auth import (
    RESET_CODE_LIFETIME,
    RESET_MAX_ATTEMPTS,
    hash_password,
    hash_reset_code,
    new_reset_code,
    new_token,
    token_expiry,
    verify_password,
)

log = logging.getLogger(__name__)
RESEND_AFTER = dt.timedelta(seconds=60)  # don't email a new code more often than this
RESET_SENT = {
    "message": "If an account exists for that email, we've sent it a 6-digit code. "
    "It expires in 15 minutes."
}

router = APIRouter(prefix="/api/auth", tags=["accounts"])


def user_out(user: User) -> UserOut:
    out = UserOut.model_validate(user)
    out.is_admin = activity.is_admin(user)
    return out


def _start_session(db, user: User) -> AuthOut:
    token, token_hash = new_token()
    db.add(AuthToken(user_id=user.id, token_hash=token_hash, expires_at=token_expiry()))
    db.commit()
    return AuthOut(token=token, user=user_out(user))


@router.post("/signup", response_model=AuthOut, status_code=status.HTTP_201_CREATED)
def signup(payload: SignupIn, request: Request, db: DbSession):
    email = payload.email.lower()
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(status_code=409, detail="An account with this email already exists.")
    is_first_user = not db.scalar(select(func.count()).select_from(User))
    user = User(email=email, name=payload.name, password_hash=hash_password(payload.password))
    db.add(user)
    db.flush()
    if is_first_user:
        # Data created before accounts existed belongs to whoever set up the app.
        claim_unowned_rows(db, user.id)
    if os.getenv("SEED_SAMPLE_DATA", "true").lower() == "true":
        seed_for_user(db, user.id)
    activity.record(db, request, user, activity.SIGNUP)
    user.last_seen_at = None if activity.is_native(request) else dt.datetime.now(dt.UTC)
    return _start_session(db, user)


@router.post("/login", response_model=AuthOut)
def login(payload: LoginIn, request: Request, db: DbSession):
    user = db.scalar(select(User).where(User.email == payload.email.lower()))
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Incorrect email or password.")
    activity.record(db, request, user, activity.LOGIN)
    return _start_session(db, user)


def _aware(value: dt.datetime) -> dt.datetime:
    # SQLite returns naive datetimes; they're stored in UTC.
    return value if value.tzinfo else value.replace(tzinfo=dt.UTC)


@router.post("/forgot-password")
def forgot_password(payload: ForgotPasswordIn, db: DbSession):
    """Email a 6-digit reset code. The answer is the same whether or not the email has
    an account, so this can't be used to find out who's signed up."""
    if not mailer.is_configured():
        raise HTTPException(
            status_code=503,
            detail="Password reset isn't available right now. Please contact support.",
        )
    user = db.scalar(select(User).where(User.email == payload.email.lower()))
    if user is None:
        return RESET_SENT
    now = dt.datetime.now(dt.UTC)
    latest = db.scalar(
        select(PasswordReset)
        .where(PasswordReset.user_id == user.id)
        .order_by(PasswordReset.id.desc())
    )
    if latest is not None and latest.created_at and _aware(latest.created_at) > now - RESEND_AFTER:
        return RESET_SENT  # a code was just sent; don't flood their inbox
    code = new_reset_code()
    db.execute(delete(PasswordReset).where(PasswordReset.user_id == user.id))
    db.add(
        PasswordReset(
            user_id=user.id,
            code_hash=hash_reset_code(user.id, code),
            expires_at=now + RESET_CODE_LIFETIME,
            created_at=now,
        )
    )
    db.commit()
    try:
        mailer.send_email(
            user.email,
            "Your Elevate Plate reset code",
            f"Your code to reset your Elevate Plate password is: {code}\n\n"
            "It expires in 15 minutes. If you didn't ask for this, you can ignore this "
            "email; your password hasn't changed.",
        )
    except Exception:  # noqa: BLE001 - never reveal whether the account exists
        log.exception("couldn't send a password reset email")
    return RESET_SENT


@router.post("/reset-password", response_model=AuthOut)
def reset_password(payload: ResetPasswordIn, db: DbSession):
    """Set a new password with an emailed code, sign out every other device, and sign in."""
    invalid = HTTPException(status_code=400, detail="That code is wrong or has expired.")
    user = db.scalar(select(User).where(User.email == payload.email.lower()))
    if user is None:
        raise invalid
    reset = db.scalar(
        select(PasswordReset)
        .where(PasswordReset.user_id == user.id)
        .order_by(PasswordReset.id.desc())
    )
    now = dt.datetime.now(dt.UTC)
    if reset is None or _aware(reset.expires_at) < now or reset.attempts >= RESET_MAX_ATTEMPTS:
        raise invalid
    if not hmac.compare_digest(reset.code_hash, hash_reset_code(user.id, payload.code)):
        reset.attempts += 1
        db.commit()
        raise invalid
    user.password_hash = hash_password(payload.password)
    db.execute(delete(PasswordReset).where(PasswordReset.user_id == user.id))
    db.execute(delete(AuthToken).where(AuthToken.user_id == user.id))
    return _start_session(db, user)


@router.get("/me", response_model=UserOut)
def me(user: CurrentUser):
    return user_out(user)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(request: Request, db: DbSession, user: CurrentUser):
    db.execute(delete(AuthToken).where(AuthToken.id == request.state.auth_token_id))
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/account", status_code=status.HTTP_204_NO_CONTENT)
def delete_account(payload: DeleteAccountIn, db: DbSession, user: CurrentUser):
    """Permanently delete the account and everything in it (required by the App Store)."""
    if not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=403, detail="That password isn't right.")
    recipe_ids = select(Recipe.id).where(Recipe.user_id == user.id)
    # Explicit deletes, children first, so this works even where foreign-key cascades
    # aren't enforced (SQLite).
    db.execute(delete(MealPlanEntry).where(MealPlanEntry.user_id == user.id))
    db.execute(delete(MealPlanEntry).where(MealPlanEntry.recipe_id.in_(recipe_ids)))
    db.execute(delete(Ingredient).where(Ingredient.recipe_id.in_(recipe_ids)))
    for model in (Recipe, DiningOut, PantryItem, GroceryItem, Profile, FoodRestriction):
        db.execute(delete(model).where(model.user_id == user.id))
    db.execute(delete(AuthToken).where(AuthToken.user_id == user.id))
    db.execute(delete(PasswordReset).where(PasswordReset.user_id == user.id))
    db.execute(delete(UsageEvent).where(UsageEvent.user_id == user.id))
    db.execute(delete(Feedback).where(Feedback.user_id == user.id))
    db.execute(delete(User).where(User.id == user.id))
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
