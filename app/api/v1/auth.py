from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user, get_optional_user
from app.api.v1.integrations import email_origin
from app.core.config import settings
from app.core.security import validate_jwt_configuration
from app.db.dependencies import get_db
from app.models.user import User
from app.models.organization import Organization, OrganizationInvitation, OrganizationRole
from app.schemas.auth import (
    AuthResponse, InvitationAcceptance, InvitationAuthResponse, InvitationToken, OrganizationSignup,
    StudentRegistration, UserCreate, UserResponse,
)
from app.services.auth_service import (
    AuthSession,
    _create_auth_session,
    authenticate_user,
    register_user,
    revoke_refresh_token,
    rotate_refresh_token,
)
from app.services.billing import aware, now_utc
from app.services.identity_invitations import accept_invitation, renew_invitation, users, valid_invitation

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
    user_data: StudentRegistration,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
) -> AuthResponse:
    if not user_data.join_code:
        raise HTTPException(403, "Open the student invitation link sent by your organization.")
    return _register(user_data, response, db)


@router.post("/register/organization", status_code=202)
def register_organization(
    user_data: OrganizationSignup,
    db: Annotated[Session, Depends(get_db)],
):
    email = str(user_data.email).lower()
    if users.get_by_email(db, email) is not None:
        raise HTTPException(409, "An account with this email already exists.")
    record = db.scalar(select(OrganizationInvitation).where(
        OrganizationInvitation.email == email, OrganizationInvitation.role == OrganizationRole.OWNER,
        OrganizationInvitation.accepted_at.is_(None),
    ).order_by(OrganizationInvitation.created_at.desc()).limit(1).with_for_update())
    if record is not None and (record.status == "sending" or (now_utc() - aware(record.due_at)).total_seconds() < 60):
        return {"status": "verification_pending", "email_configured": email_origin() is not None}
    if record is None:
        record = OrganizationInvitation(email=email, role=OrganizationRole.OWNER)
        db.add(record)
    record.registration = {
        "name": user_data.organization_name, "kind": user_data.organization_kind.value,
        "website": str(user_data.website) if user_data.website else None,
        "institution_details": (user_data.institution_details or "").strip() or None,
    }
    renew_invitation(record, days=1)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(select(OrganizationInvitation.id).where(
            OrganizationInvitation.email == email, OrganizationInvitation.role == OrganizationRole.OWNER,
            OrganizationInvitation.accepted_at.is_(None),
        ))
        if existing is None:
            raise
    return {"status": "verification_pending", "email_configured": email_origin() is not None}


@router.post("/invitations/preview")
def preview_onboarding(payload: InvitationToken, response: Response, db: Annotated[Session, Depends(get_db)]):
    response.headers["Cache-Control"] = "private, no-store"
    invitation = valid_invitation(db, payload.token)
    organization = db.get(Organization, invitation.organization_id) if invitation.organization_id else None
    return {
        "email": invitation.email, "role": invitation.role,
        "organization": organization.name if organization else invitation.registration["name"],
        "existing_account": users.get_by_email(db, invitation.email) is not None,
        "interview_verification": invitation.round_invitation_id is not None,
    }


@router.post("/invitations/accept", response_model=InvitationAuthResponse)
def accept_onboarding(
    payload: InvitationAcceptance, request: Request, response: Response,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User | None, Depends(get_optional_user)],
):
    _validate_cookie_request_origin(request)
    response.headers["Cache-Control"] = "private, no-store"
    try:
        validate_jwt_configuration()
        account, destination, interview_invitation, interview_token = accept_invitation(db, payload.token, payload.password, user)
        session = _create_auth_session(db, account)
    except RuntimeError as error:
        db.rollback()
        raise HTTPException(503, "Authentication is not configured.") from error
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(409, "The organization or account changed. Reopen the link and try again.") from error
    _return_auth_session(response, session)
    return InvitationAuthResponse(
        **session.response.model_dump(), destination=destination, interview_invitation=interview_invitation,
        interview_token=interview_token,
    )


def _register(user_data: StudentRegistration, response: Response, db: Session) -> AuthResponse:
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
