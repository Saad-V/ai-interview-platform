from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.core.config import settings
from app.db.dependencies import get_db
from app.models.user import User
from app.schemas.auth import AuthResponse, UserCreate, UserResponse
from app.services.auth_service import (
    AuthSession,
    authenticate_user,
    register_user,
    revoke_refresh_token,
    rotate_refresh_token,
)

router = APIRouter(prefix="/auth", tags=["Authentication"])
REFRESH_COOKIE_NAME = "aiin_refresh_token"
REFRESH_COOKIE_PATH = "/api/v1/auth"



def _validate_cookie_request_origin(request: Request) -> None:
    """Reject cross-origin cookie operations from origins outside our allowlist."""
    origin = request.headers.get("origin")
    if origin and origin not in settings.parsed_cors_allowed_origins:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Request origin is not allowed.",
        )


def _set_refresh_cookie(response: Response, raw_token: str) -> None:
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=raw_token,
        max_age=settings.refresh_token_expire_days * 24 * 60 * 60,
        path=REFRESH_COOKIE_PATH,
        domain=settings.refresh_cookie_domain,
        secure=settings.refresh_cookie_secure,
        httponly=True,
        samesite=settings.refresh_cookie_samesite,
    )


def _clear_refresh_cookie(response: Response) -> None:
    response.delete_cookie(
        key=REFRESH_COOKIE_NAME,
        path=REFRESH_COOKIE_PATH,
        domain=settings.refresh_cookie_domain,
        secure=settings.refresh_cookie_secure,
        httponly=True,
        samesite=settings.refresh_cookie_samesite,
    )


def _return_auth_session(response: Response, auth_session: AuthSession) -> AuthResponse:
    _set_refresh_cookie(response, auth_session.refresh_token)
    return auth_session.response


@router.post(
    "/register",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
)
def register(
    user_data: UserCreate,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
) -> AuthResponse:
    try:
        auth_session = register_user(db, user_data)
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication is not configured. Set JWT_SECRET_KEY.",
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    return _return_auth_session(response, auth_session)


@router.post("/login", response_model=AuthResponse)
def login(
    user_data: UserCreate,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
) -> AuthResponse:
    try:
        auth_session = authenticate_user(
            db,
            str(user_data.email),
            user_data.password,
        )
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication is not configured. Set JWT_SECRET_KEY.",
        ) from exc
    if auth_session is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return _return_auth_session(response, auth_session)


@router.post("/refresh", response_model=AuthResponse)
def refresh(
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
) -> AuthResponse | Response:
    _validate_cookie_request_origin(request)
    raw_token = request.cookies.get(REFRESH_COOKIE_NAME)
    try:
        auth_session = rotate_refresh_token(db, raw_token)
    except RuntimeError as exc:
        error_response = JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"detail": "Authentication is not configured. Set JWT_SECRET_KEY."},
        )
        _clear_refresh_cookie(error_response)
        return error_response

    if auth_session is None:
        error_response = JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content={"detail": "Refresh token is invalid or expired. Please sign in again."},
            headers={"WWW-Authenticate": "Bearer"},
        )
        _clear_refresh_cookie(error_response)
        return error_response
    return _return_auth_session(response, auth_session)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
) -> Response:
    _validate_cookie_request_origin(request)
    revoke_refresh_token(db, request.cookies.get(REFRESH_COOKIE_NAME))
    _clear_refresh_cookie(response)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.get("/me", response_model=UserResponse)
def get_me(
    current_user: Annotated[User, Depends(get_current_user)],
) -> User:
    return current_user
