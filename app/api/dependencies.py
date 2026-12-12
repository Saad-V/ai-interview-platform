import uuid
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.db.dependencies import get_db
from app.models.interview_session import InterviewSession
from app.models.user import User
from app.core.security import decode_access_token
from app.repositories.user_repository import UserRepository
from app.services.organization_access import (
    INVITATION_REQUIRED, can_start_personal_interview, interview_visible_to, is_campaign_interview,
)

bearer_scheme = HTTPBearer(auto_error=False)
user_repository = UserRepository()


def get_optional_user(
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(bearer_scheme)
    ],
    db: Annotated[Session, Depends(get_db)],
) -> User | None:
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired authentication credentials.",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if credentials is None:
        return None

    try:
        payload = decode_access_token(credentials.credentials)
        user_id = uuid.UUID(payload["sub"])
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication is not configured. Set JWT_SECRET_KEY.",
        ) from exc
    except (KeyError, TypeError, ValueError, jwt.InvalidTokenError) as exc:
        raise unauthorized from exc

    user = db.query(User).filter(User.id == user_id).first()
    if user is None:
        raise unauthorized
    return user


def get_current_user(user: Annotated[User | None, Depends(get_optional_user)]) -> User:
    if user is None:
        raise HTTPException(401, "Sign in to continue.", headers={"WWW-Authenticate": "Bearer"})
    return user


def require_owned_interview_session(
    session_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> InterviewSession:
    session = (
        db.query(InterviewSession)
        .filter(
            InterviewSession.id == session_id,
            interview_visible_to(current_user.id),
        )
        .first()
    )
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Interview session not found.",
        )
    return session


def require_playable_interview(
    interview: Annotated[InterviewSession, Depends(require_owned_interview_session)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> InterviewSession:
    if not is_campaign_interview(db, interview) and (
        interview.organization_id is not None or not can_start_personal_interview(db, current_user)
    ):
        raise HTTPException(403, INVITATION_REQUIRED)
    return interview
