from datetime import datetime, timedelta, timezone

import jwt
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.dependencies import current_user
from app.models import Cart, OneTimeToken, OneTimeTokenPurpose, RefreshToken, User
from app.rate_limit import RateLimit
from app.schemas import (
    AuthActionResponse,
    ChangePasswordRequest,
    ForgotPasswordRequest,
    LoginRequest,
    RefreshRequest,
    RegisterRequest,
    ResetPasswordRequest,
    TokenActionRequest,
    TokenPair,
    UserOut,
)
from app.security import (
    create_opaque_token,
    create_token,
    decode_token,
    hash_opaque_token,
    hash_password,
    verify_password,
)

router = APIRouter(prefix="/auth", tags=["Authentication"])
auth_limit = RateLimit(limit=20, window_seconds=60, namespace="auth")
recovery_limit = RateLimit(limit=10, window_seconds=300, namespace="recovery")
settings = get_settings()


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def issue_tokens(db: Session, user: User) -> TokenPair:
    access, _, _ = create_token(user.id, "access")
    refresh, jti, expires = create_token(user.id, "refresh")
    db.add(RefreshToken(user_id=user.id, jti=jti, expires_at=expires))
    db.commit()
    return TokenPair(access_token=access, refresh_token=refresh)


def issue_one_time_token(db: Session, user: User, purpose: OneTimeTokenPurpose) -> str:
    raw, digest = create_opaque_token()
    db.execute(
        update(OneTimeToken)
        .where(
            OneTimeToken.user_id == user.id,
            OneTimeToken.purpose == purpose,
            OneTimeToken.used_at.is_(None),
        )
        .values(used_at=utcnow())
    )
    db.add(OneTimeToken(
        user_id=user.id,
        purpose=purpose,
        token_hash=digest,
        expires_at=utcnow() + timedelta(minutes=settings.one_time_token_minutes),
    ))
    db.commit()
    return raw


def action_response(message: str, token: str | None = None) -> AuthActionResponse:
    # Raw one-time tokens are returned only for local/test integration.
    debug = token if settings.environment in {"development", "test"} else None
    return AuthActionResponse(message=message, debug_token=debug)


@router.post("/register", response_model=TokenPair, status_code=201)
def register(payload: RegisterRequest, db: Session = Depends(get_db), _: None = Depends(auth_limit)):
    if db.scalar(select(User).where(User.email == payload.email.lower())):
        raise HTTPException(status_code=409, detail="Email is already registered")
    user = User(
        email=payload.email.lower(),
        full_name=payload.full_name,
        password_hash=hash_password(payload.password),
    )
    db.add(user)
    db.flush()
    db.add(Cart(user_id=user.id))
    db.commit()
    db.refresh(user)
    return issue_tokens(db, user)


@router.post("/login", response_model=TokenPair)
def login(payload: LoginRequest, db: Session = Depends(get_db), _: None = Depends(auth_limit)):
    user = db.scalar(select(User).where(User.email == payload.email.lower()))
    invalid = not user or not verify_password(payload.password, user.password_hash)
    if user:
        locked_until = aware(user.locked_until)
        if locked_until and locked_until > utcnow():
            raise HTTPException(status_code=423, detail="Account is temporarily locked")
        if invalid:
            user.failed_login_attempts += 1
            if user.failed_login_attempts >= settings.login_max_attempts:
                user.locked_until = utcnow() + timedelta(minutes=settings.login_lock_minutes)
                user.failed_login_attempts = 0
            db.commit()
    if invalid:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="User account is inactive")
    if settings.require_email_verification and not user.is_verified:
        raise HTTPException(status_code=403, detail="Email verification is required")
    user.failed_login_attempts = 0
    user.locked_until = None
    user.last_login_at = utcnow()
    db.commit()
    return issue_tokens(db, user)


@router.post("/refresh", response_model=TokenPair)
def refresh(payload: RefreshRequest, db: Session = Depends(get_db)):
    try:
        claims = decode_token(payload.refresh_token)
        if claims.get("type") != "refresh":
            raise ValueError("Invalid token type")
        token = db.scalar(select(RefreshToken).where(RefreshToken.jti == claims["jti"]))
        expiry = aware(token.expires_at) if token else None
        if not token or token.revoked or not expiry or expiry <= utcnow():
            raise ValueError("Refresh token is unavailable")
        user = db.get(User, int(claims["sub"]))
        if not user or not user.is_active:
            raise ValueError("User is unavailable")
        token.revoked = True
        db.flush()
        return issue_tokens(db, user)
    except (jwt.PyJWTError, ValueError, KeyError):
        db.rollback()
        raise HTTPException(status_code=401, detail="Invalid or expired refresh token")


@router.post("/logout", response_model=AuthActionResponse)
def logout(payload: RefreshRequest, db: Session = Depends(get_db)):
    try:
        claims = decode_token(payload.refresh_token)
        token = db.scalar(select(RefreshToken).where(RefreshToken.jti == claims.get("jti")))
        if token:
            token.revoked = True
            db.commit()
    except jwt.PyJWTError:
        pass
    return AuthActionResponse(message="Logged out")


@router.post("/logout-all", response_model=AuthActionResponse)
def logout_all(user: User = Depends(current_user), db: Session = Depends(get_db)):
    db.execute(update(RefreshToken).where(RefreshToken.user_id == user.id).values(revoked=True))
    db.commit()
    return AuthActionResponse(message="All sessions were revoked")


@router.post("/email-verification/request", response_model=AuthActionResponse)
def request_email_verification(user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.is_verified:
        return AuthActionResponse(message="Email is already verified")
    raw = issue_one_time_token(db, user, OneTimeTokenPurpose.EMAIL_VERIFICATION)
    return action_response("Verification instructions were generated", raw)


@router.post("/email-verification/confirm", response_model=AuthActionResponse)
def confirm_email_verification(payload: TokenActionRequest, db: Session = Depends(get_db)):
    token = db.scalar(select(OneTimeToken).where(
        OneTimeToken.token_hash == hash_opaque_token(payload.token),
        OneTimeToken.purpose == OneTimeTokenPurpose.EMAIL_VERIFICATION,
    ))
    if not token or token.used_at is not None or aware(token.expires_at) <= utcnow():
        raise HTTPException(status_code=400, detail="Invalid or expired verification token")
    user = db.get(User, token.user_id)
    if not user:
        raise HTTPException(status_code=400, detail="Invalid verification token")
    user.is_verified = True
    token.used_at = utcnow()
    db.commit()
    return AuthActionResponse(message="Email verified successfully")


@router.post("/password/forgot", response_model=AuthActionResponse)
def forgot_password(payload: ForgotPasswordRequest, db: Session = Depends(get_db), _: None = Depends(recovery_limit)):
    user = db.scalar(select(User).where(User.email == payload.email.lower()))
    raw = None
    if user and user.is_active:
        raw = issue_one_time_token(db, user, OneTimeTokenPurpose.PASSWORD_RESET)
    return action_response("If the account exists, password reset instructions were generated", raw)


@router.post("/password/reset", response_model=AuthActionResponse)
def reset_password(payload: ResetPasswordRequest, db: Session = Depends(get_db)):
    token = db.scalar(select(OneTimeToken).where(
        OneTimeToken.token_hash == hash_opaque_token(payload.token),
        OneTimeToken.purpose == OneTimeTokenPurpose.PASSWORD_RESET,
    ))
    if not token or token.used_at is not None or aware(token.expires_at) <= utcnow():
        raise HTTPException(status_code=400, detail="Invalid or expired password-reset token")
    user = db.get(User, token.user_id)
    if not user or not user.is_active:
        raise HTTPException(status_code=400, detail="Invalid password-reset token")
    user.password_hash = hash_password(payload.new_password)
    user.failed_login_attempts = 0
    user.locked_until = None
    token.used_at = utcnow()
    db.execute(update(RefreshToken).where(RefreshToken.user_id == user.id).values(revoked=True))
    db.commit()
    return AuthActionResponse(message="Password reset successfully")


@router.post("/password/change", response_model=AuthActionResponse)
def change_password(
    payload: ChangePasswordRequest,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    if not verify_password(payload.current_password, user.password_hash):
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    if verify_password(payload.new_password, user.password_hash):
        raise HTTPException(status_code=400, detail="New password must be different")
    user.password_hash = hash_password(payload.new_password)
    db.execute(update(RefreshToken).where(RefreshToken.user_id == user.id).values(revoked=True))
    db.commit()
    return AuthActionResponse(message="Password changed; existing refresh sessions were revoked")


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(current_user)):
    return user
