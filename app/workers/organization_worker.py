"""Process campaign imports, outbox delivery, profile parsing and billing reconciliation."""

import logging
import time
import uuid
from pathlib import Path
from datetime import timedelta

import httpx
from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select, update

from app.api.v1.integrations import email_origin
from app.core.config import settings
from app.db.session import session_local
from app.models.campaign import Campaign, CampaignDescription, Invitation, ResumeVersion
from app.models.commerce import AttemptBilling, Checkout, Invoice
from app.models.integrations import EmailDelivery, GoogleConnection, GoogleImport, GoogleImportRow, ReportEmail, StatementEmail
from app.models.interview_session import InterviewSession
from app.models.organization import Organization, OrganizationInvitation, OrganizationMembership, OrganizationRole, OrganizationStudent
from app.models.report import Report
from app.models.user import User
from app.services.billing import aware, build_invoice, now_utc, organization_lock, periods_ready_to_close, reconcile_organization
from app.services.campaigns import observed_skills, read_resume_text, save_resume_version
from app.services.checkout_lifecycle import OPEN_CHECKOUT_STATUSES, expire_due_checkouts
from app.services.email_templates import action_email
from app.utils.file_storage import private_document_path
from app.services.candidate_profile_service import generate_candidate_profile
from app.services.google_imports import GoogleImportGateway, token_request
from app.services.job_profile_service import generate_job_profile
from app.services.integration_secrets import decrypt
from app.services.mailpit import send_mailpit
from app.services.organization_access import interview_visible_to
from app.services.payments import RazorpayGateway, reconcile_payment
from app.services.retention import prune_operational_metadata
from app.services.program_rounds import process_round, validate_round_invitation
from app.services.round_email import round_email
from app.services.usage_meter import UsageScope, track_usage

logger = logging.getLogger(__name__)
resend_ready_at = 0.0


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
    if "roster" in job.mapping:
        process_roster_batch(job, lease, encrypted)
        return True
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


def process_roster_batch(job, lease, encrypted):
    plan = job.mapping["roster"]
    start = int(job.cursor or 0)
    batch = plan[start:start + 5]
    gateway = None
    if encrypted and any(row["files"] and row["status"] != "review" for row in batch):
        try:
            gateway = GoogleImportGateway(token_request(refresh_token=decrypt(encrypted))["access_token"])
        except (HTTPException, httpx.HTTPError, KeyError, ValueError):
            pass
    try:
        for entry in batch:
            files, errors = [], []
            if entry["status"] != "review":
                for identifier in entry["files"]:
                    if gateway is None:
                        errors.append("Connect Google to retrieve the resume.")
                        break
                    try:
                        files.append(gateway.download(identifier))
                    except (HTTPException, httpx.HTTPError, KeyError, ValueError):
                        errors.append("A resume could not be downloaded from Drive.")
            if not persist_roster_row(job, lease, entry, files, errors):
                return
    finally:
        if gateway:
            gateway.close()
    with session_local.begin() as db:
        current = db.scalar(select(GoogleImport).where(GoogleImport.id == job.id).with_for_update())
        if current.status == "processing" and aware(current.claimed_at) == lease:
            offset = start + len(batch)
            current.claimed_at = None
            current.cursor = str(offset) if offset < len(plan) else None
            current.status = "queued" if current.cursor else "completed"


def persist_roster_row(job, lease, entry, files, errors):
    paths = []
    try:
        with session_local.begin() as db:
            if not organization_lock(db, job.organization_id).active:
                return False
            current = db.scalar(select(GoogleImport).where(GoogleImport.id == job.id).with_for_update())
            if current.status != "processing" or aware(current.claimed_at) != lease:
                return False
            key = str(entry["position"])
            row = db.scalar(select(GoogleImportRow).where(GoogleImportRow.import_id == job.id, GoogleImportRow.source_key == key))
            if row and row.status == "imported":
                return True
            if row is None:
                row = GoogleImportRow(import_id=job.id, source_key=key)
                db.add(row)
            row.status, row.reason = "review", entry["reason"]
            if entry["status"] == "review":
                return True
            fields = entry["fields"]
            record = db.scalar(select(OrganizationStudent).where(
                OrganizationStudent.organization_id == job.organization_id,
                func.lower(OrganizationStudent.email) == fields["email"],
            ))
            number = fields["student_number"]
            other = db.scalar(select(OrganizationStudent).where(
                OrganizationStudent.organization_id == job.organization_id,
                func.lower(OrganizationStudent.student_number) == number.lower(),
            )) if number else None
            if (other and other != record) or (record and (
                not record.active or (number and record.student_number and number.lower() != record.student_number.lower())
            )):
                row.reason = "The roster changed. Check the email and USN for conflicts."
                return True
            if record is None:
                record = OrganizationStudent(id=uuid.uuid4(), organization_id=job.organization_id, source=job.source_type, **fields)
                db.add(record)
                db.flush()
            for filename, content in files:
                try:
                    version, path = save_resume_version(
                        db, record.organization_id, record.user_id, filename, content, job.source_type, record=record, defer=True,
                    )
                    if path:
                        paths.append(path)
                    row.resume_version_id = version.id
                    db.flush()
                except HTTPException as error:
                    errors.append(str(error.detail))
            row.status = "review" if errors or entry["resume"] == "Unrecognized resume reference" else "imported"
            row.reason = (
                errors[0] if errors else entry["resume"] if not row.resume_version_id else None
            )
        return True
    except Exception:
        for path in paths:
            path.unlink(missing_ok=True)
        raise


def claim_due_email(db, model, now):
    db.execute(update(model).where(
        model.status == "sending", model.claimed_at < now - timedelta(minutes=5),
    ).values(status="uncertain"))
    return db.scalar(select(model).where(
        model.status == "queued", model.due_at <= now,
    ).order_by(model.due_at).limit(1).with_for_update(skip_locked=True))


def send_resend(message, *, idempotency_key):
    global resend_ready_at
    try:
        response = httpx.post(
            "https://api.resend.com/emails", headers={
                "Authorization": f"Bearer {settings.resend_api_key}",
                "Idempotency-Key": idempotency_key,
            },
            json=message, timeout=15,
        )
        if response.status_code == 429 or response.headers.get("ratelimit-remaining") == "0":
            delay = response.headers.get("retry-after") or response.headers.get("ratelimit-reset") or "1"
            resend_ready_at = time.monotonic() + (max(1, int(delay)) if delay.isdecimal() else 1)
        if response.is_success:
            message_id = response.json().get("id")
            if isinstance(message_id, str) and 0 < len(message_id) <= 120:
                return "sent", message_id
        elif response.status_code == 429:
            return "queued", None
        elif response.status_code == 409 and response.json().get("name") == "concurrent_idempotent_requests":
            return "queued", None
        elif response.is_client_error:
            return "failed", None
    except (httpx.ConnectError, httpx.ConnectTimeout):
        return "queued", None
    except (httpx.HTTPError, ValueError, AttributeError):
        pass
    return "uncertain", None


def finish_email_delivery(db, model, delivery_id, claimed_at, status, message_id):
    delivery = db.scalar(select(model).where(model.id == delivery_id).with_for_update())
    if delivery is None or delivery.status != "sending" or not delivery.claimed_at or aware(delivery.claimed_at) != claimed_at:
        return
    delivery.status, delivery.provider_message_id = status, message_id
    if status == "queued":
        delivery.status = "failed" if delivery.attempts >= 5 else "queued"
        delivery.due_at = now_utc() + timedelta(seconds=30 * 2 ** delivery.attempts)
    if isinstance(delivery, (EmailDelivery, OrganizationInvitation)) and delivery.status in {"sent", "failed"}:
        delivery.encrypted_token = None


def send_email(message, *, idempotency_key):
    sender = send_mailpit if settings.email_backend == "mailpit" else send_resend
    return sender(message, idempotency_key=idempotency_key)


def process_due_round():
    with session_local.begin() as db:
        return process_round(db, now_utc(), mail_ready=bool(email_origin() and settings.integration_encryption_key))


def process_email():
    origin = email_origin()
    if origin is None or time.monotonic() < resend_ready_at:
        return False
    now = now_utc()
    with session_local.begin() as db:
        delivery = claim_due_email(db, EmailDelivery, now)
        if delivery is None:
            return False
        invitation = db.get(Invitation, delivery.invitation_id)
        if invitation.revision != delivery.invitation_revision:
            delivery.status, delivery.encrypted_token = "cancelled", None
            return True
        reminder = delivery.kind == "reminder"
        subject = settings.email_reminder_subject if reminder else settings.email_invitation_subject
        if invitation.occurrence_id:
            try:
                _, occurrence, record, organization = validate_round_invitation(db, invitation, now)
            except HTTPException:
                delivery.status, delivery.encrypted_token = "cancelled", None
                return True
            message = round_email(
                occurrence, invitation, record, organization, subject=subject, origin=origin,
                token=decrypt(invitation.encrypted_token), sender=settings.email_from_address, delivery_id=delivery.id,
                reminder=reminder,
            )
        else:
            campaign = db.get(Campaign, invitation.campaign_id)
            student = db.get(User, invitation.student_id)
            member = find_student(db, invitation.organization_id, student.email, None)
            organization = db.get(Organization, invitation.organization_id)
            if not organization.active or not member or campaign.status != "active" or invitation.revoked_at or aware(invitation.expires_at) <= now:
                delivery.status, delivery.encrypted_token = "cancelled", None
                return True
            message = {
                "from": settings.email_from_address, "to": student.email,
                "subject": f"{subject} | {organization.name}".replace("\r", " ").replace("\n", " "),
                **action_email(
                    title="Interview reminder" if reminder else "Interview invitation",
                    intro=(
                        f"Your invitation to {campaign.name} from {organization.name} is still open."
                        if reminder else f"{organization.name} invited you to {campaign.name}."
                    ),
                    label="Open interview invitation",
                    url=f"{origin}/invite#{decrypt(delivery.encrypted_token)}",
                    note=(
                        "Sign in with the email address that received this invitation. "
                        f"This link expires on {aware(invitation.expires_at):%d %B %Y at %H:%M} UTC."
                    ),
                ),
                "tags": [{"name": "aiin_delivery", "value": str(delivery.id)}],
            }
        delivery.status, delivery.claimed_at = "sending", now
        delivery.attempts += 1
        delivery_id = delivery.id
    status, message_id = send_email(message, idempotency_key=f"aiin/invitation/{delivery_id}")
    with session_local.begin() as db:
        finish_email_delivery(db, EmailDelivery, delivery_id, now, status, message_id)
    return True


def process_report_email():
    origin = email_origin()
    if origin is None or time.monotonic() < resend_ready_at:
        return False
    now = now_utc()
    with session_local.begin() as db:
        delivery = claim_due_email(db, ReportEmail, now)
        if delivery is None:
            return False
        report = db.get(Report, delivery.report_id)
        interview = db.get(InterviewSession, report.interview_session_id)
        recipient = db.scalar(select(User.email).select_from(InterviewSession)
                              .join(User, User.id == InterviewSession.user_id).where(
                                  InterviewSession.id == interview.id, interview_visible_to(interview.user_id),
                              ))
        if not recipient:
            delivery.status = "cancelled"
            return True
        delivery.status, delivery.claimed_at = "sending", now
        delivery.attempts += 1
        delivery_id = delivery.id
        message = {
            "from": settings.email_from_address, "to": recipient,
            "subject": "Your AiiN interview report is ready",
            **action_email(
                title="Your interview report is ready",
                intro="Sign in with the account you used for your interview to see your feedback.",
                label="View interview report",
                url=f"{origin}/sessions/{interview.id}",
            ),
            "tags": [{"name": "aiin_report_delivery", "value": str(delivery.id)}],
        }
    status, message_id = send_email(message, idempotency_key=f"aiin/report/{delivery_id}")
    with session_local.begin() as db:
        finish_email_delivery(db, ReportEmail, delivery_id, now, status, message_id)
    return True


def process_onboarding_email():
    origin = email_origin()
    if origin is None or time.monotonic() < resend_ready_at:
        return False
    now = now_utc()
    with session_local.begin() as db:
        invite = claim_due_email(db, OrganizationInvitation, now)
        if invite is None:
            return False
        organization = db.get(Organization, invite.organization_id) if invite.organization_id else None
        if (invite.revoked_at or invite.accepted_at or not invite.encrypted_token or aware(invite.expires_at) <= now
                or (organization and not organization.active)):
            invite.status, invite.encrypted_token = "cancelled", None
            return True
        if invite.round_invitation_id:
            admission = db.get(Invitation, invite.round_invitation_id)
            try:
                _, occurrence, record, _ = validate_round_invitation(db, admission, now)
            except HTTPException:
                invite.status, invite.encrypted_token = "cancelled", None
                return True
            if record.email.lower() != invite.email.lower():
                invite.status, invite.encrypted_token = "cancelled", None
                return True
            subject = "Verify your email for your interview"
            title, label = "Verify your interview email", "Verify email"
            context = f"Continue to {occurrence.settings['name']} at {organization.name}. This verification link can be used once."
        elif invite.campaign_id:
            campaign = db.get(Campaign, invite.campaign_id)
            record = db.get(OrganizationStudent, invite.student_record_id)
            if not campaign or campaign.status != "active" or not record or not record.active or record.email != invite.email:
                invite.status, invite.encrypted_token = "cancelled", None
                return True
            subject = "Your interview invitation"
            title, label = "Interview invitation", "Open interview invitation"
            context = (
                f"{organization.name} invited you to {campaign.name}. "
                "Open the invitation to verify your email and continue to interview setup."
            )
        elif invite.registration:
            subject = "Verify your email to register your organization"
            title, label = "Finish registering your organization", "Verify organization email"
            context = f"Verify this email address to finish setting up {invite.registration['name']} on AiiN."
        else:
            subject = "Your invitation to join an organization on AiiN"
            title, label = "Join your organization on AiiN", "Accept team invitation"
            context = f"{organization.name} invited you to join its team."
        invite.status, invite.claimed_at = "sending", now
        invite.attempts += 1
        invite_id = invite.id
        generation = f"{invite.id.hex}-{invite.token_digest[:16]}"
        message = {
            "from": settings.email_from_address, "to": invite.email, "subject": subject,
            **action_email(
                title=title, intro=context, label=label,
                url=f"{origin}/accept-invitation#{decrypt(invite.encrypted_token)}",
                note=f"This link expires on {aware(invite.expires_at):%d %B %Y at %H:%M} UTC.",
            ),
            "tags": [{"name": "aiin_onboarding_delivery", "value": generation}],
        }
    status, message_id = send_email(message, idempotency_key=f"aiin/onboarding/{generation}")
    with session_local.begin() as db:
        finish_email_delivery(db, OrganizationInvitation, invite_id, now, status, message_id)
    return True


def process_statement_email():
    if not settings.billing_statement_email_enabled or time.monotonic() < resend_ready_at:
        return False
    origin = email_origin()
    if not origin:
        return False
    now = now_utc()
    with session_local.begin() as db:
        delivery = claim_due_email(db, StatementEmail, now)
        if delivery is None:
            return False
        invoice = db.get(Invoice, delivery.invoice_id)
        organization = db.get(Organization, invoice.organization_id)
        recipient = db.scalar(select(User.email).join(OrganizationMembership, OrganizationMembership.user_id == User.id).where(
            OrganizationMembership.organization_id == organization.id, OrganizationMembership.active.is_(True),
            OrganizationMembership.role == OrganizationRole.OWNER,
        ).order_by(OrganizationMembership.created_at, OrganizationMembership.id).limit(1))
        if not organization.active or not recipient:
            delivery.status = "cancelled"
            return True
        delivery.status, delivery.claimed_at = "sending", now
        delivery.attempts += 1
        delivery_id = delivery.id
        message = {
            "from": settings.email_from_address, "to": recipient, "subject": f"AiiN usage statement for {invoice.period}",
            **action_email(
                title="Your usage statement is ready",
                intro=f"Review the balance and download the {invoice.period} usage statement for {organization.name}.",
                label="View usage statement",
                url=f"{origin}/organization/{organization.slug}/billing?period={invoice.period}",
            ),
            "tags": [{"name": "aiin_statement_delivery", "value": str(delivery_id)}],
        }
    status, message_id = send_email(message, idempotency_key=f"aiin/statement/{delivery_id}")
    with session_local.begin() as db:
        finish_email_delivery(db, StatementEmail, delivery_id, now, status, message_id)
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
        version_id, source, storage_path = version.id, version.extracted_text, version.storage_path
        usage = UsageScope(organization_id=version.organization_id, student_id=version.student_id, operation="resume_parse")
    profile = None
    try:
        if not source:
            path = private_document_path(storage_path)
            if path is None:
                raise ValueError("Resume file is missing.")
            source = read_resume_text(Path(path))
        with track_usage(usage):
            profile = generate_candidate_profile(source).model_dump(mode="json")
    except Exception:
        logger.warning("Resume version %s could not be profiled.", version_id)
    with session_local.begin() as db:
        version = db.scalar(select(ResumeVersion).where(ResumeVersion.id == version_id).with_for_update())
        if version.parsing_status == "processing" and aware(version.updated_at) == now:
            version.extracted_text = source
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
    with session_local() as db:
        eligible = periods_ready_to_close(db)
    for org_id, period in eligible:
        try:
            with session_local.begin() as db:
                build_invoice(db, org_id, period)
        except HTTPException as exc:
            if exc.status_code != 409:
                raise


def reconcile_due_payments():
    now = now_utc()
    with session_local.begin() as db:
        expire_due_checkouts(db, now)
    if not settings.razorpay_key_id or not settings.razorpay_key_secret:
        return
    with session_local.begin() as db:
        rows = db.scalars(select(Checkout).where(
            or_(Checkout.status.in_(OPEN_CHECKOUT_STATUSES), and_(
                Checkout.status == "expired", Checkout.provider_order_id.is_not(None),
                Checkout.created_at >= now - timedelta(days=2),
            )),
            Checkout.created_at < now - timedelta(minutes=2),
            or_(Checkout.reconcile_after.is_(None), Checkout.reconcile_after <= now),
        ).order_by(Checkout.reconcile_after.asc().nulls_first(), Checkout.created_at)
          .limit(8).with_for_update(skip_locked=True)).all()
        checkout_ids = [row.id for row in rows]
        for row in rows:
            delay = timedelta(days=1) if aware(row.created_at) < now - timedelta(days=2) else timedelta(minutes=15)
            row.reconcile_after = now + delay
    if not checkout_ids:
        return
    gateway = RazorpayGateway()
    for checkout_id in checkout_ids:
        try:
            with session_local() as db:
                row = db.get(Checkout, checkout_id)
                if row and (row.status in OPEN_CHECKOUT_STATUSES or (row.status == "expired" and row.provider_order_id)):
                    reconcile_payment(db, row, gateway)
                    db.commit()
        except HTTPException as exc:
            logger.warning("Payment reconciliation for checkout %s returned HTTP %s.", checkout_id, exc.status_code)


def main():
    logging.basicConfig(level=logging.INFO)
    next_reconciliation = 0
    next_retention = 0
    while True:
        worked = False
        for next_job in (process_due_round, process_email, process_onboarding_email, process_report_email,
                         process_statement_email, process_import, process_profile, process_description):
            try:
                worked = next_job() or worked
            except Exception:
                logger.exception("Organization worker task failed: %s", next_job.__name__)
        if time.monotonic() >= next_reconciliation:
            next_reconciliation = time.monotonic() + 30
            for reconcile in (reconcile_due_billing, reconcile_due_payments):
                try:
                    reconcile()
                except Exception:
                    logger.exception("Organization worker task failed: %s", reconcile.__name__)
        if time.monotonic() >= next_retention:
            next_retention = time.monotonic() + 3600
            try:
                with session_local.begin() as db:
                    prune_operational_metadata(db)
            except Exception:
                logger.exception("Operational metadata cleanup failed.")
        if not worked:
            time.sleep(2)


if __name__ == "__main__":
    main()
