from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import uuid

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import (
    create_access_token,
    create_refresh_token,
    hash_refresh_token,
    hash_password,
    validate_jwt_configuration,
    verify_password,
)
from app.models.refresh_token import RefreshToken
from app.models.user import User
from app.repositories.refresh_token_repository import RefreshTokenRepository
from app.repositories.user_repository import UserRepository
from app.schemas.auth import AuthResponse, StudentRegistration, UserCreate
from app.services.organization_onboarding import join_student_workspace

user_repository = UserRepository()
refresh_token_repository = RefreshTokenRepository()


@dataclass(frozen=True)
class AuthSession:
    """Public auth response plus the one-time refresh secret for the cookie."""

    response: AuthResponse
    refresh_token: str


def _new_refresh_record(
    *,
    user_id: uuid.UUID,
    family_id: uuid.UUID,
    raw_token: str,
    now: datetime,
) -> RefreshToken:
    return RefreshToken(
        id=uuid.uuid4(),
        user_id=user_id,
        family_id=family_id,
        token_hash=hash_refresh_token(raw_token),
        expires_at=now + timedelta(days=settings.refresh_token_expire_days),
    )


def _create_auth_session(db: Session, user: User, *, workspace_slug: str | None = None) -> AuthSession:
    now = datetime.now(timezone.utc)
    raw_refresh_token = create_refresh_token()
    refresh_record = _new_refresh_record(
        user_id=user.id,
        family_id=uuid.uuid4(),
        raw_token=raw_refresh_token,
        now=now,
    )
    refresh_token_repository.add(db, refresh_record)
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise

    return AuthSession(
        response=AuthResponse(
            access_token=create_access_token(str(user.id)),
            user=user,
            workspace_slug=workspace_slug,
        ),
        refresh_token=raw_refresh_token,
    )


def register_user(db: Session, user_data: UserCreate) -> AuthSession:
    validate_jwt_configuration()
    email = str(user_data.email).lower()
    if user_repository.get_by_email(db, email) is not None:
        raise ValueError("An account with this email already exists.")

    try:
        workspace = None
        user = user_repository.create(
            db,
            email=email,
            hashed_password=hash_password(user_data.password),
            account_type="student",
        )
        if isinstance(user_data, StudentRegistration):
            user.display_name = user_data.display_name
            if user_data.join_code:
                workspace = join_student_workspace(db, user, user_data.join_code)
        return _create_auth_session(db, user, workspace_slug=workspace.slug if workspace else None)
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError as exc:
        db.rollback()
        if user_repository.get_by_email(db, email) is not None:
            raise ValueError("An account with this email already exists.") from exc
        raise


def authenticate_user(
    db: Session,
    email: str,
    password: str,
) -> AuthSession | None:
    validate_jwt_configuration()
    user = user_repository.get_by_email(db, email.lower())
    if user is None or not verify_password(password, user.hashed_password):
        return None
    return _create_auth_session(db, user)


def rotate_refresh_token(db: Session, raw_token: str | None) -> AuthSession | None:
    """Rotate a single-use refresh token and detect replay within its family."""
    validate_jwt_configuration()
    if not raw_token:
        return None

    now = datetime.now(timezone.utc)
    record = refresh_token_repository.get_by_hash_for_update(
        db,
        hash_refresh_token(raw_token),
    )
    if record is None:
        return None

    # Reuse of a consumed token is treated as token theft: revoke the whole
    # device/session family, including any replacement token already issued.
    if record.revoked_at is not None:
        refresh_token_repository.revoke_family(db, record.family_id, now)
        db.commit()
        return None

    expires_at = record.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at <= now:
        refresh_token_repository.revoke_family(db, record.family_id, now)
        db.commit()
        return None

    user = db.query(User).filter(User.id == record.user_id).first()
    if user is None:
        refresh_token_repository.revoke_family(db, record.family_id, now)
        db.commit()
        return None

    replacement_secret = create_refresh_token()
    replacement = _new_refresh_record(
        user_id=user.id,
        family_id=record.family_id,
        raw_token=replacement_secret,
        now=now,
    )
    try:
        refresh_token_repository.add(db, replacement)
        db.flush()
        record.revoked_at = now
        record.replaced_by_id = replacement.id
        db.commit()
    except Exception:
        db.rollback()
        raise

    return AuthSession(
        response=AuthResponse(
            access_token=create_access_token(str(user.id)),
            user=user,
        ),
        refresh_token=replacement_secret,
    )


def revoke_refresh_token(db: Session, raw_token: str | None) -> None:
    if not raw_token:
        return
    record = refresh_token_repository.get_by_hash_for_update(
        db,
        hash_refresh_token(raw_token),
    )
    if record is None or record.revoked_at is not None:
        return
    refresh_token_repository.revoke_family(
        db,
        record.family_id,
        datetime.now(timezone.utc),
    )
    db.commit()
