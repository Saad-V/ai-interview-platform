import json
import secrets
import uuid
from datetime import timedelta
from urllib.parse import urlsplit

from fastapi import APIRouter, Cookie, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.api.v1.organizations import CurrentUser, Database, ROSTER_READERS, commit, record_event, require_staff
from app.core.config import settings
from app.models.integrations import EmailDelivery, GoogleConnection, GoogleImport, GoogleImportRow, GoogleOAuthState, ReportEmail, StatementEmail
from app.models.organization import Organization, OrganizationInvitation, OrganizationRole
from app.services.billing import aware, now_utc
from app.services.google_imports import FILE_ID, SCOPES, authorize_url, token_request
from app.services.integration_secrets import decrypt, digest, encrypt, opaque_token
from app.services.resend_webhook import valid_resend_signature

router = APIRouter(tags=["Google ingestion and email"])
OAUTH_COOKIE = "aiin_google_oauth"
CALLBACK_PATH = "/api/v1/integrations/google/callback"


class ImportData(BaseModel):
    source_type: str = Field(pattern=r"^(forms|sheets)$")
    source_id: str
    file_field: str = Field(min_length=1, max_length=200)
    email_field: str | None = Field(default=None, max_length=200)
    student_field: str | None = Field(default=None, max_length=200)
    sheet_tab: str | None = Field(default=None, max_length=100)


def public_url():
    value = (settings.public_app_url or "").rstrip("/")
    parsed = urlsplit(value)
    if not parsed.hostname or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment:
        raise HTTPException(503, "Set PUBLIC_APP_URL to the frontend origin.")
    if parsed.scheme != "https" and not (parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost"}):
        raise HTTPException(503, "PUBLIC_APP_URL must use HTTPS outside local development.")
    return value


def email_origin() -> str | None:
    if settings.email_backend == "resend" and (not settings.resend_api_key or not settings.resend_from_email):
        return None
    try:
        origin = public_url()
        if settings.email_backend == "mailpit" and urlsplit(origin).hostname not in {"localhost", "127.0.0.1"}:
            return None
        return origin
    except (HTTPException, ValueError):
        return None


@router.post("/organizations/{organization_id}/google/authorize")
def connect_google(organization_id: uuid.UUID, db: Database, user: CurrentUser, response: Response):
    require_staff(db, organization_id, user.id, roles={OrganizationRole.OWNER})
    public_url()
    state, verifier, browser = opaque_token(), opaque_token(), opaque_token()
    url = authorize_url(state, verifier)
    db.add(GoogleOAuthState(
        organization_id=organization_id, user_id=user.id, state_digest=digest(state), browser_digest=digest(browser),
        encrypted_verifier=encrypt(verifier), expires_at=now_utc() + timedelta(minutes=10),
    ))
    commit(db, "OAuth state could not be saved.")
    response.set_cookie(
        OAUTH_COOKIE, browser, max_age=600, httponly=True, samesite="lax",
        secure=(settings.google_redirect_uri or "").startswith("https://"), path=CALLBACK_PATH,
    )
    return {"authorization_url": url}


@router.get("/integrations/google/callback")
def google_callback(
    db: Database, state: str = Query(min_length=40, max_length=100),
    code: str | None = Query(default=None, max_length=2048),
    browser: str | None = Cookie(default=None, alias=OAUTH_COOKIE),
):
    pending = db.scalar(select(GoogleOAuthState).where(GoogleOAuthState.state_digest == digest(state)).with_for_update())
    if (
        pending is None or aware(pending.expires_at) <= now_utc() or not browser
        or not secrets.compare_digest(pending.browser_digest, digest(browser))
    ):
        raise HTTPException(400, "OAuth state is invalid or expired.")
    organization_id, user_id, verifier = pending.organization_id, pending.user_id, decrypt(pending.encrypted_verifier)
    require_staff(db, organization_id, user_id, roles={OrganizationRole.OWNER})
    db.delete(pending)
    commit(db, "OAuth state could not be consumed.")
    if not code:
        organization = db.get(Organization, organization_id)
        response = RedirectResponse(f"{public_url()}/organization/{organization.slug}/imports?google=cancelled", status_code=303)
        response.delete_cookie(OAUTH_COOKIE, path=CALLBACK_PATH)
        return response
    try:
        credentials = token_request(code=code, verifier=verifier)
    except Exception as exc:
        raise HTTPException(502, "Google authorization could not be confirmed.") from exc
    refresh_token = credentials.get("refresh_token")
    if not refresh_token:
        raise HTTPException(409, "Google did not return offline access. Authorize again.")
    if not set(SCOPES).issubset(set(str(credentials.get("scope", "")).split())):
        raise HTTPException(409, "Google did not grant the required Forms, Sheets and Drive access.")
    require_staff(db, organization_id, user_id, roles={OrganizationRole.OWNER}, lock=True)
    connection = db.scalar(select(GoogleConnection).where(GoogleConnection.organization_id == organization_id))
    if connection is None:
        connection = GoogleConnection(id=uuid.uuid4(), organization_id=organization_id, encrypted_refresh_token=encrypt(refresh_token))
        db.add(connection)
    else:
        connection.encrypted_refresh_token = encrypt(refresh_token)
    record_event(db, organization_id, user_id, "integration.google.connected", connection.id)
    commit(db, "Google connection could not be saved.")
    organization = db.get(Organization, organization_id)
    response = RedirectResponse(f"{public_url()}/organization/{organization.slug}/imports?google=connected", status_code=303, headers={
        "Referrer-Policy": "no-referrer",
    })
    response.delete_cookie(OAUTH_COOKIE, path=CALLBACK_PATH)
    return response


@router.delete("/organizations/{organization_id}/google", status_code=204)
def disconnect_google(organization_id: uuid.UUID, db: Database, user: CurrentUser):
    require_staff(db, organization_id, user.id, roles={OrganizationRole.OWNER}, lock=True)
    connection = db.scalar(select(GoogleConnection).where(GoogleConnection.organization_id == organization_id))
    if connection:
        record_event(db, organization_id, user.id, "integration.google.disconnected", connection.id)
        db.delete(connection)
        commit(db, "Google connection could not be removed.")


@router.post("/organizations/{organization_id}/google/imports", status_code=202)
def new_import(organization_id: uuid.UUID, payload: ImportData, db: Database, user: CurrentUser):
    require_staff(db, organization_id, user.id, roles=ROSTER_READERS, lock=True)
    if not FILE_ID.fullmatch(payload.source_id):
        raise HTTPException(422, "Enter a Forms or Sheets resource ID.")
    if payload.source_type == "sheets" and (not payload.sheet_tab or not (payload.email_field or payload.student_field)):
        raise HTTPException(422, "Sheets imports require a tab and an email or student number column.")
    if db.scalar(select(GoogleConnection.id).where(GoogleConnection.organization_id == organization_id)) is None:
        raise HTTPException(409, "Connect Google before starting an import.")
    job = GoogleImport(
        id=uuid.uuid4(), organization_id=organization_id, source_type=payload.source_type, source_id=payload.source_id,
        mapping=payload.model_dump(exclude={"source_type", "source_id"}),
    )
    db.add(job)
    record_event(db, organization_id, user.id, "integration.google.import.queued", job.id)
    commit(db, "Import could not be queued.")
    return {"id": job.id, "status": job.status}


@router.get("/organizations/{organization_id}/google/imports")
def list_imports(organization_id: uuid.UUID, db: Database, user: CurrentUser):
    require_staff(db, organization_id, user.id, roles=ROSTER_READERS)
    imports = db.scalars(select(GoogleImport).where(GoogleImport.organization_id == organization_id)
                         .order_by(GoogleImport.created_at.desc()).limit(100))
    return {
        "connected": db.scalar(select(GoogleConnection.id).where(GoogleConnection.organization_id == organization_id)) is not None,
        "imports": [{"id": item.id, "status": item.status, "error": item.error, "source": item.source_type,
                     "created_at": item.created_at, "total": len(item.mapping["roster"]) if "roster" in item.mapping else None}
                    for item in imports],
    }


@router.get("/organizations/{organization_id}/google/imports/{import_id}")
def import_rows(organization_id: uuid.UUID, import_id: uuid.UUID, db: Database, user: CurrentUser,
                offset: int = Query(0, ge=0)):
    require_staff(db, organization_id, user.id, roles=ROSTER_READERS)
    job = db.scalar(select(GoogleImport).where(GoogleImport.id == import_id, GoogleImport.organization_id == organization_id))
    if job is None:
        raise HTTPException(404, "Import not found.")
    query = select(GoogleImportRow).where(GoogleImportRow.import_id == import_id)
    counts = dict(db.execute(select(GoogleImportRow.status, func.count()).where(
        GoogleImportRow.import_id == import_id,
    ).group_by(GoogleImportRow.status)).all())
    rows = db.scalars(query.order_by(GoogleImportRow.created_at, GoogleImportRow.id).offset(offset).limit(100))
    roster = job.mapping.get("roster")
    return {"status": job.status, "error": job.error, "processed": sum(counts.values()), "counts": counts,
            "total": len(roster) if roster is not None else None, "rows": [{
                "status": item.status, "reason": item.reason, "resume_version_id": item.resume_version_id,
                "position": item.source_key, "email": roster[int(item.source_key) - 1]["fields"].get("email") if roster else None,
            } for item in rows]}


@router.post("/organizations/{organization_id}/google/imports/{import_id}/retry", status_code=202)
def retry_import(organization_id: uuid.UUID, import_id: uuid.UUID, db: Database, user: CurrentUser):
    require_staff(db, organization_id, user.id, roles=ROSTER_READERS, lock=True)
    job = db.scalar(select(GoogleImport).where(
        GoogleImport.id == import_id, GoogleImport.organization_id == organization_id,
    ).with_for_update())
    if job is None:
        raise HTTPException(404, "Import not found.")
    if job.status == "processing":
        raise HTTPException(409, "Import is processing.")
    job.status, job.error, job.cursor = "queued", None, None
    commit(db, "Import could not be retried.")
    return {"status": job.status}


RESEND_EVENTS = {
    "email.sent": "sent", "email.delivered": "delivered", "email.failed": "failed",
    "email.bounced": "bounced", "email.complained": "complained", "email.suppressed": "failed",
}
DELIVERY_PROGRESS = {"sent": 1, "failed": 2, "delivered": 3, "bounced": 4, "complained": 5}
DELIVERY_TAGS = {
    "aiin_delivery": EmailDelivery,
    "aiin_report_delivery": ReportEmail,
    "aiin_statement_delivery": StatementEmail,
    "aiin_onboarding_delivery": OrganizationInvitation,
}


def find_email_delivery(db, message_id, tags):
    for tag, model in DELIVERY_TAGS.items():
        value = tags.get(tag)
        if not isinstance(value, str):
            continue
        record_id, generation = value.split("-", 1) if model is OrganizationInvitation and "-" in value else (value, None)
        try:
            delivery_id = uuid.UUID(record_id)
        except ValueError:
            return None
        delivery = db.get(model, delivery_id, with_for_update=True)
        if delivery is None or delivery.provider_message_id not in {None, message_id}:
            return None
        if model is OrganizationInvitation and generation != delivery.token_digest[:16]:
            return None
        if delivery.provider_message_id is None and not delivery.claimed_at:
            return None
        return delivery
    for model in DELIVERY_TAGS.values():
        delivery = db.scalar(select(model).where(model.provider_message_id == message_id).with_for_update())
        if delivery is not None:
            return delivery
    return None


@router.post("/webhooks/resend")
async def delivery_webhook(request: Request, db: Database):
    raw = await request.body()
    if len(raw) > 262_144:
        raise HTTPException(413, "Webhook too large.")
    secret = settings.resend_webhook_secret
    if not secret or not valid_resend_signature(raw, request.headers, secret, now_utc()):
        raise HTTPException(401, "Invalid email webhook signature.")
    try:
        payload = json.loads(raw)
    except ValueError as exc:
        raise HTTPException(400, "Invalid email webhook.") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("type"), str):
        raise HTTPException(400, "Invalid email webhook.")
    if not (status := RESEND_EVENTS.get(payload["type"])):
        return {"status": "ignored"}
    data = payload.get("data")
    message_id = data.get("email_id") if isinstance(data, dict) else None
    if not isinstance(message_id, str) or not 0 < len(message_id) <= 120:
        raise HTTPException(422, "Message ID is required.")
    tags = data.get("tags")
    delivery = find_email_delivery(db, message_id, tags if isinstance(tags, dict) else {})
    if delivery is None or delivery.status == "cancelled":
        return {"status": "ignored"}
    delivery.provider_message_id = message_id
    if DELIVERY_PROGRESS[status] > DELIVERY_PROGRESS.get(delivery.status, 0):
        delivery.status = status
        if isinstance(delivery, (EmailDelivery, OrganizationInvitation)):
            delivery.encrypted_token = None
    commit(db, "Delivery status could not be recorded.")
    return {"status": "received"}
