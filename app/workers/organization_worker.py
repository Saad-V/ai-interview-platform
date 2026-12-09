"""Process campaign imports, outbox delivery, profile parsing and billing reconciliation."""

import logging
import time
from datetime import timedelta

import httpx
from fastapi import HTTPException
from sqlalchemy import and_, exists, or_, select, update
from sqlalchemy.orm import aliased

from app.api.v1.integrations import public_url
from app.core.config import settings
from app.db.session import session_local
from app.models.campaign import Campaign, CampaignDescription, Invitation, ResumeVersion
from app.models.commerce import AttemptBilling, Invoice
from app.models.integrations import EmailDelivery, GoogleConnection, GoogleImport, GoogleImportRow
from app.models.organization import Organization, OrganizationMembership, OrganizationRole
from app.models.user import User
from app.services.billing import aware, build_invoice, current_period, now_utc, organization_lock, reconcile_organization
from app.services.campaigns import observed_skills, save_resume_version
from app.services.candidate_profile_service import generate_candidate_profile
from app.services.google_imports import GoogleImportGateway, token_request
from app.services.job_profile_service import generate_job_profile
from app.services.integration_secrets import decrypt
from app.services.usage_meter import UsageScope, track_usage

logger = logging.getLogger(__name__)


def find_student(db, organization_id, email, number):
    if not (email or number):
        return None
    statement = select(OrganizationMembership.user_id).join(User, User.id == OrganizationMembership.user_id).where(
        OrganizationMembership.organization_id == organization_id, OrganizationMembership.role == OrganizationRole.STUDENT,
        OrganizationMembership.active.is_(True),
    )
    if email:
        statement = statement.where(User.email == email.strip().casefold())
    if number:
        statement = statement.where(OrganizationMembership.student_number == number.strip())
    return db.scalar(statement.limit(1))


def persist_import_row(job_id, organization_id, lease, source_key, email, student_number, file, error):
    path = None
    try:
        with session_local.begin() as db:
            if not organization_lock(db, organization_id).active:
                raise ValueError("Organization is suspended.")
            job = db.scalar(select(GoogleImport).where(GoogleImport.id == job_id).with_for_update())
            if job.status != "processing" or aware(job.claimed_at) != lease:
                return False
            row = db.scalar(select(GoogleImportRow).where(GoogleImportRow.import_id == job_id, GoogleImportRow.source_key == source_key))
            if row and row.status in {"imported", "duplicate"}:
                return True
            if row is None:
                row = GoogleImportRow(import_id=job_id, source_key=source_key, status="failed")
                db.add(row)
            student_id = find_student(db, organization_id, email, student_number)
            if student_id is None:
                row.status, row.reason = "review", "No exact active enrollment matched this response."
            elif error:
                row.status, row.reason = "review", error
            else:
                try:
                    version, path = save_resume_version(db, organization_id, student_id, *file, "google")
                    row.status = "duplicate" if path is None else "imported"
                    row.reason, row.resume_version_id = None, version.id
                except HTTPException as exc:
                    row.status, row.reason = "review", str(exc.detail)[:200]
        return True
    except Exception:
        if path:
            path.unlink(missing_ok=True)
        raise


def process_import():
    lease = now_utc()
    with session_local.begin() as db:
        job = db.scalar(select(GoogleImport).join(Organization, Organization.id == GoogleImport.organization_id).where(
            Organization.active.is_(True), or_(
                GoogleImport.status == "queued",
                and_(GoogleImport.status == "processing", GoogleImport.claimed_at < lease - timedelta(minutes=10)),
            ),
        ).order_by(GoogleImport.updated_at).limit(1).with_for_update(of=GoogleImport, skip_locked=True))
        if job is None:
            return False
        job.status, job.claimed_at = "processing", lease
        connection = db.scalar(select(GoogleConnection).where(GoogleConnection.organization_id == job.organization_id))
        org_id, job_id = job.organization_id, job.id
        encrypted = connection.encrypted_refresh_token if connection else None
        db.flush()
        db.expunge(job)
    gateway = None
    next_cursor = None
    error = None
    try:
        if encrypted is None:
            raise HTTPException(409, "Google connection is missing.")
        credentials = token_request(refresh_token=decrypt(encrypted))
        gateway = GoogleImportGateway(credentials["access_token"])
        rows, next_cursor = gateway.fetch(job)
        for source_key, email, student_number, file_id in rows:
            file, problem = None, None
            if file_id is None:
                problem = "Resume file ID is missing or unrecognized."
            else:
                try:
                    file = gateway.download(file_id)
                except (httpx.HTTPError, HTTPException, KeyError, ValueError):
                    problem = "Unable to access or download the Drive document."
            if not persist_import_row(job_id, org_id, lease, source_key, email, student_number, file, problem):
                return True
    except (httpx.HTTPError, HTTPException, KeyError, ValueError) as exc:
        error = str(exc.detail)[:240] if isinstance(exc, HTTPException) else "Google import could not be completed."
    finally:
        if gateway:
            gateway.close()
    with session_local.begin() as db:
        current = db.scalar(select(GoogleImport).where(GoogleImport.id == job_id).with_for_update())
        if current.status == "processing" and aware(current.claimed_at) == lease:
            current.status = "failed" if error else ("queued" if next_cursor else "completed")
            current.error, current.claimed_at = error, None
            if not error:
                current.cursor = next_cursor
    return True


def process_email():
    if not settings.postmark_server_token or not settings.postmark_from_email or not settings.public_app_url:
        return False
    now = now_utc()
    origin = public_url()
    with session_local.begin() as db:
        db.execute(update(EmailDelivery).where(
            EmailDelivery.status == "sending", EmailDelivery.claimed_at < now - timedelta(minutes=5),
        ).values(status="uncertain"))
        delivery = db.scalar(select(EmailDelivery).where(
            EmailDelivery.status == "queued", EmailDelivery.due_at <= now,
        ).order_by(EmailDelivery.due_at).limit(1).with_for_update(skip_locked=True))
        if delivery is None:
            return False
        invitation = db.get(Invitation, delivery.invitation_id)
        campaign = db.get(Campaign, invitation.campaign_id)
        student = db.get(User, invitation.student_id)
        member = find_student(db, invitation.organization_id, student.email, None)
        organization = db.get(Organization, invitation.organization_id)
        if (
            not organization.active or not member or campaign.status != "active" or invitation.revoked_at
            or aware(invitation.expires_at) <= now or invitation.revision != delivery.invitation_revision
        ):
            delivery.status, delivery.encrypted_token = "cancelled", None
            return True
        delivery.status, delivery.claimed_at = "sending", now
        delivery.attempts += 1
        delivery_id = delivery.id
        subject = settings.postmark_reminder_subject if delivery.kind == "reminder" else settings.postmark_invitation_subject
        message = {
            "From": settings.postmark_from_email, "To": student.email,
            "Subject": f"{subject} | {organization.name}".replace("\r", " ").replace("\n", " "),
            "TextBody": (
                f"{organization.name} invited you to {campaign.name}. Sign in with your enrolled account.\n\n"
                f"{origin}/invite#{decrypt(delivery.encrypted_token)}\n\n"
                f"Expires {invitation.expires_at:%d %B %Y %H:%M} UTC."
            ),
            "Metadata": {"aiin_delivery": str(delivery.id)}, "MessageStream": "outbound",
        }
    status, message_id = "uncertain", None
    try:
        response = httpx.post(
            "https://api.postmarkapp.com/email", headers={"X-Postmark-Server-Token": settings.postmark_server_token},
            json=message, timeout=15,
        )
        if response.is_success and response.json().get("MessageID"):
            status, message_id = "sent", response.json()["MessageID"]
        elif response.status_code == 429:
            status = "queued"
        elif response.is_client_error:
            status = "failed"
    except (httpx.HTTPError, ValueError):
        pass
    with session_local.begin() as db:
        delivery = db.scalar(select(EmailDelivery).where(EmailDelivery.id == delivery_id).with_for_update())
        if delivery.status == "sending":
            delivery.status, delivery.provider_message_id = status, message_id
            if status == "queued":
                delivery.status = "failed" if delivery.attempts >= 5 else "queued"
                delivery.due_at = now_utc() + timedelta(seconds=30 * 2 ** delivery.attempts)
            if delivery.status in {"sent", "failed"}:
                delivery.encrypted_token = None
    return True


def process_profile():
    now = now_utc()
    with session_local.begin() as db:
        version = db.scalar(select(ResumeVersion).join(Organization, Organization.id == ResumeVersion.organization_id).where(
            Organization.active.is_(True),
            or_(
                ResumeVersion.parsing_status == "pending",
                and_(ResumeVersion.parsing_status == "processing", ResumeVersion.updated_at < now - timedelta(minutes=10)),
            ),
        ).order_by(ResumeVersion.created_at).limit(1).with_for_update(of=ResumeVersion, skip_locked=True))
        if version is None:
            return False
        version.parsing_status, version.updated_at = "processing", now
        version_id, source = version.id, version.extracted_text
        usage = UsageScope(organization_id=version.organization_id, student_id=version.student_id, operation="resume_parse")
    profile = None
    try:
        with track_usage(usage):
            profile = generate_candidate_profile(source).model_dump(mode="json")
    except Exception:
        logger.warning("Resume version %s could not be profiled.", version_id)
    with session_local.begin() as db:
        version = db.scalar(select(ResumeVersion).where(ResumeVersion.id == version_id).with_for_update())
        if version.parsing_status == "processing" and aware(version.updated_at) == now:
            version.profile, version.parsing_status = profile, "ready" if profile else "failed"
    return True


def process_description():
    now = now_utc()
    with session_local.begin() as db:
        document = db.scalar(select(CampaignDescription).join(Organization, Organization.id == CampaignDescription.organization_id).where(
            Organization.active.is_(True),
            or_(
                CampaignDescription.analysis_status == "pending",
                and_(CampaignDescription.analysis_status == "processing", CampaignDescription.updated_at < now - timedelta(minutes=10)),
            ),
        ).order_by(CampaignDescription.created_at).limit(1).with_for_update(of=CampaignDescription, skip_locked=True))
        if document is None:
            return False
        document.analysis_status, document.updated_at = "processing", now
        document_id, text = document.id, document.description_text
        usage = UsageScope(organization_id=document.organization_id, operation="job_description_parse")
    profile = None
    try:
        with track_usage(usage):
            profile = generate_job_profile(text)
    except Exception:
        logger.warning("Job description %s could not be profiled.", document_id)
    with session_local.begin() as db:
        document = db.scalar(select(CampaignDescription).where(CampaignDescription.id == document_id).with_for_update())
        if document.analysis_status == "processing" and aware(document.updated_at) == now:
            document.analysis_status = "ready" if profile else "failed"
            if profile:
                if not document.required_skills:
                    document.required_skills = observed_skills(text, profile.required_skills)[:50]
                if not document.preferred_skills:
                    document.preferred_skills = observed_skills(text, profile.preferred_skills)[:50]
    return True


def reconcile_due_billing():
    with session_local() as db:
        org_ids = db.scalars(select(AttemptBilling.organization_id).where(AttemptBilling.state == "reserved").distinct()).all()
    for org_id in org_ids:
        with session_local.begin() as db:
            reconcile_organization(db, org_id)
    blocker = aliased(AttemptBilling)
    with session_local() as db:
        eligible = db.execute(select(AttemptBilling.organization_id, AttemptBilling.period).outerjoin(
            Invoice, (Invoice.organization_id == AttemptBilling.organization_id) & (Invoice.period == AttemptBilling.period),
        ).where(
            Invoice.id.is_(None), AttemptBilling.period < current_period(), AttemptBilling.state == "settled",
            ~exists(select(1).where(
                blocker.organization_id == AttemptBilling.organization_id, blocker.period == AttemptBilling.period,
                blocker.state.in_(["reserved", "needs_review"]),
            )),
        ).distinct().order_by(AttemptBilling.period, AttemptBilling.organization_id).limit(50)).all()
    for org_id, period in eligible:
        try:
            with session_local.begin() as db:
                build_invoice(db, org_id, period)
        except HTTPException as exc:
            if exc.status_code != 409:
                raise


def main():
    logging.basicConfig(level=logging.INFO)
    next_reconciliation = 0
    while True:
        worked = False
        for next_job in (process_email, process_import, process_profile, process_description):
            try:
                worked = next_job() or worked
            except Exception:
                logger.exception("Organization worker task failed: %s", next_job.__name__)
        if time.monotonic() >= next_reconciliation:
            next_reconciliation = time.monotonic() + 30
            try:
                reconcile_due_billing()
            except Exception:
                logger.exception("Billing reconciliation failed.")
        if not worked:
            time.sleep(2)


if __name__ == "__main__":
    main()
