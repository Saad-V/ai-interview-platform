import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select, update

from app.models.campaign import Campaign, CampaignAttempt, Invitation
from app.models.integrations import EmailDelivery
from app.models.organization import Organization, OrganizationInvitation, OrganizationMembership, OrganizationRole, OrganizationStudent
from app.models.scheduling import ProgramOccurrence, ProgramSchedule
from app.models.user import User
from app.services.billing import add_months, aware, now_utc, organization_lock
from app.services.integration_secrets import digest, encrypt, opaque_token
from app.services.round_capacity import release_round, release_round_slots, round_policy


def zone(name):
    try:
        return ZoneInfo(name)
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise HTTPException(422, "Enter a valid timezone, such as Asia/Kolkata.") from exc


def local_time(value, tz):
    if value.tzinfo is not None:
        raise HTTPException(422, "Enter local dates and times for the selected timezone.")
    start = value.replace(tzinfo=tz)
    instant = start.astimezone(timezone.utc)
    if instant.astimezone(tz).replace(tzinfo=None) != value or start.utcoffset() != start.replace(fold=1).utcoffset():
        raise HTTPException(422, "Choose an unambiguous local time outside the daylight-saving transition.")
    return instant


def planned_dates(rule):
    if rule.cadence == "custom":
        if not rule.custom_dates or len(set(rule.custom_dates)) != len(rule.custom_dates):
            raise HTTPException(422, "Enter distinct dates for the custom schedule.")
        if any(value.tzinfo is not None for value in rule.custom_dates):
            raise HTTPException(422, "Enter local dates and times for the selected timezone.")
        return sorted(rule.custom_dates)
    if rule.first_at is None:
        raise HTTPException(422, "Enter the first round date and time.")
    count = 1 if rule.cadence == "once" else rule.round_count
    try:
        if rule.cadence == "monthly":
            return [add_months(rule.first_at, index) for index in range(count)]
        interval = 14 if rule.cadence == "fortnightly" else 7
        return [rule.first_at + timedelta(days=index * interval) for index in range(count)]
    except (ValueError, OverflowError) as exc:
        raise HTTPException(422, "The recurrence extends beyond the supported calendar.") from exc


def eligible_records(db, organization_id, ids):
    return db.scalars(select(OrganizationStudent).outerjoin(
        OrganizationMembership,
        (OrganizationMembership.organization_id == OrganizationStudent.organization_id)
        & (OrganizationMembership.user_id == OrganizationStudent.user_id),
    ).outerjoin(User, User.id == OrganizationStudent.user_id).where(
        OrganizationStudent.organization_id == organization_id, OrganizationStudent.id.in_(ids),
        OrganizationStudent.active.is_(True),
        OrganizationStudent.user_id.is_(None) | (
            OrganizationMembership.active.is_(True) & (OrganizationMembership.role == OrganizationRole.STUDENT)
            & (func.lower(User.email) == func.lower(OrganizationStudent.email))
        ),
    ).order_by(OrganizationStudent.id)).all()


def round_configuration(campaign, rule, local_at, ids, now, *, previous=None):
    defaults = previous or {
        "name": campaign.name, "company": campaign.company, "role": campaign.role, "criteria": campaign.criteria,
        "difficulty": campaign.difficulty, "duration_minutes": campaign.duration_minutes,
        "max_attempts": campaign.max_attempts, "description_id": str(campaign.description_id),
        "rubric_version": "rubric-v1",
    }
    settings = {**defaults, **rule.overrides.model_dump(exclude_none=True)}
    duration = timedelta(minutes=settings["duration_minutes"] if rule.fixed else rule.window_minutes)
    if duration < timedelta(minutes=settings["duration_minutes"]):
        raise HTTPException(422, "The availability window must cover the interview duration.")
    try:
        starts = local_time(local_at, zone(rule.timezone))
        closes = starts + duration
        release = starts - timedelta(minutes=rule.release_lead_minutes)
        reminder = (starts if rule.fixed else closes) - timedelta(minutes=rule.reminder_lead_minutes)
    except OverflowError as exc:
        raise HTTPException(422, "Choose a date within the supported calendar.") from exc
    if starts <= now:
        raise HTTPException(422, "Round availability must start in the future.")
    if rule.release_lead_minutes and release < now:
        raise HTTPException(422, "The invitation release time has passed. Shorten the lead time or change the start date.")
    if rule.reminder_lead_minutes and reminder <= release:
        raise HTTPException(422, "Schedule the reminder after the invitation release.")
    return {
        "opens_at": starts, "closes_at": closes, "release_at": release,
        "reminder_at": reminder if rule.reminder_lead_minutes else None,
        "timezone": rule.timezone, "fixed": rule.fixed, "settings": settings,
        "participant_ids": sorted(str(item) for item in ids),
    }


def staged_round_invitation(db, token, *, require_open=False, now=None):
    now = now or now_utc()
    invitation = db.scalar(select(Invitation).where(
        Invitation.token_digest == digest(token), Invitation.occurrence_id.is_not(None),
    ).execution_options(populate_existing=True))
    return validate_round_invitation(db, invitation, now, require_open=require_open)


def validate_round_invitation(db, invitation, now, *, require_open=False):
    if not invitation or not invitation.occurrence_id or invitation.revoked_at or aware(invitation.expires_at) <= now:
        raise HTTPException(404, "This interview link is invalid, expired, or cancelled.")
    occurrence = db.get(ProgramOccurrence, invitation.occurrence_id, populate_existing=True)
    if occurrence.status != "dispatched" or aware(occurrence.closes_at) <= now:
        raise HTTPException(404, "This interview round is unavailable.")
    campaign = db.get(Campaign, occurrence.campaign_id)
    organization = db.get(Organization, occurrence.organization_id)
    records = eligible_records(db, occurrence.organization_id, [invitation.student_record_id])
    if campaign.status != "active" or not organization.active or not records:
        raise HTTPException(404, "This interview round is unavailable.")
    if require_open and aware(occurrence.opens_at) > now:
        raise HTTPException(409, "This interview round has not opened yet.")
    return invitation, occurrence, records[0], organization


def queue_round_email(db, invitation, kind, due_at, key):
    db.add(EmailDelivery(
        organization_id=invitation.organization_id, invitation_id=invitation.id,
        invitation_revision=invitation.revision, kind=kind, due_at=due_at,
        idempotency_key=f"{invitation.id}:{key}",
    ))


def dispatch_round(db, occurrence, now):
    records = eligible_records(db, occurrence.organization_id, [uuid.UUID(value) for value in occurrence.participant_ids])
    if not records:
        close_round(db, occurrence, "cancelled", now)
        return
    skipped = len(occurrence.participant_ids) - len(records)
    if skipped:
        release_round_slots(db, occurrence, skipped * occurrence.settings["max_attempts"], "round_ineligible")
    for record in records:
        token = opaque_token()
        invitation = Invitation(
            id=uuid.uuid4(), organization_id=occurrence.organization_id, campaign_id=occurrence.campaign_id,
            occurrence_id=occurrence.id, student_record_id=record.id, student_id=record.user_id,
            token_digest=digest(token), encrypted_token=encrypt(token), expires_at=occurrence.closes_at, revision=1,
        )
        db.add(invitation)
        queue_round_email(db, invitation, "invitation", occurrence.release_at, "initial")
    occurrence.status = "dispatched"


def round_invitations(db, occurrence):
    return db.scalars(select(Invitation).where(Invitation.occurrence_id == occurrence.id))


def close_round(db, occurrence, status, now):
    release_round(db, occurrence)
    occurrence.status = status
    for invitation in round_invitations(db, occurrence):
        invitation.encrypted_token = None
        if status == "cancelled":
            invitation.revoked_at = now
    invitations = select(Invitation.id).where(Invitation.occurrence_id == occurrence.id)
    cancel_queued_deliveries(db, invitations, now)


def cancel_queued_deliveries(db, invitations, now):
    db.execute(update(EmailDelivery).where(
        EmailDelivery.invitation_id.in_(invitations), EmailDelivery.status == "queued",
    ).values(status="cancelled", encrypted_token=None))
    db.execute(update(OrganizationInvitation).where(
        OrganizationInvitation.round_invitation_id.in_(invitations), OrganizationInvitation.accepted_at.is_(None),
        OrganizationInvitation.revoked_at.is_(None),
    ).values(revoked_at=now, encrypted_token=None))


def current_round_deliveries():
    return select(EmailDelivery).join(
        Invitation, (Invitation.id == EmailDelivery.invitation_id)
        & (Invitation.revision == EmailDelivery.invitation_revision),
    ).where(EmailDelivery.kind.in_(["invitation", "resend"]))


def pending_round_delivery(occurrence_id):
    return current_round_deliveries().where(
        Invitation.occurrence_id == occurrence_id, EmailDelivery.status.in_(["queued", "sending"]),
    ).exists()


def queue_round_reminders(db, occurrence, now, *, automatic=False):
    attempted = select(CampaignAttempt.invitation_id).join(Invitation, Invitation.id == CampaignAttempt.invitation_id).where(
        Invitation.occurrence_id == occurrence.id,
    )
    sent = current_round_deliveries().with_only_columns(EmailDelivery.invitation_id).where(
        Invitation.occurrence_id == occurrence.id, EmailDelivery.status.in_(["sent", "delivered"]),
    )
    invitations = db.scalars(select(Invitation).where(
        Invitation.occurrence_id == occurrence.id, Invitation.id.not_in(attempted),
        Invitation.id.in_(sent), Invitation.revoked_at.is_(None),
    ))
    count = 0
    for invitation in invitations:
        queue_round_email(db, invitation, "reminder", now, "reminder")
        count += 1
    if count or automatic:
        occurrence.reminded_at = now
    return count


def process_round(db, now, *, mail_ready):
    active = ("scheduled", "blocked", "dispatched")
    due = ProgramOccurrence.closes_at <= now
    if mail_ready:
        due = or_(
            due,
            and_(ProgramSchedule.paused.is_(False), ProgramOccurrence.status.in_(["scheduled", "blocked"]),
                 ProgramOccurrence.release_at <= now, or_(
                     ProgramOccurrence.status != "blocked", ProgramOccurrence.updated_at <= now - timedelta(minutes=1),
                 )),
            and_(ProgramOccurrence.status == "dispatched", ProgramOccurrence.reminder_at <= now,
                 ProgramOccurrence.reminded_at.is_(None), ~pending_round_delivery(ProgramOccurrence.id)),
        )
    selected = db.execute(select(ProgramOccurrence.id, ProgramOccurrence.organization_id).join(
        ProgramSchedule, ProgramSchedule.id == ProgramOccurrence.schedule_id,
    ).where(ProgramOccurrence.status.in_(active), due)
      .order_by(ProgramOccurrence.closes_at, ProgramOccurrence.release_at).limit(1)).first()
    if not selected:
        return False
    organization = organization_lock(db, selected.organization_id)
    occurrence = db.get(ProgramOccurrence, selected.id, populate_existing=True)
    if occurrence.status not in active:
        return False
    campaign = db.get(Campaign, occurrence.campaign_id)
    if aware(occurrence.closes_at) <= now:
        close_round(db, occurrence, "expired", now)
    elif campaign.status == "archived" or not organization.active:
        close_round(db, occurrence, "cancelled", now)
    elif occurrence.status == "dispatched":
        if (occurrence.reminded_at or not occurrence.reminder_at or aware(occurrence.reminder_at) > now
                or db.scalar(select(pending_round_delivery(occurrence.id)))):
            return False
        queue_round_reminders(db, occurrence, now, automatic=True)
    elif (db.get(ProgramSchedule, occurrence.schedule_id).paused or aware(occurrence.release_at) > now
          or (occurrence.status == "blocked" and aware(occurrence.updated_at) > now - timedelta(minutes=1))):
        return False
    else:
        try:
            round_policy(db, organization.id)
            if campaign.status != "active":
                raise HTTPException(409)
        except HTTPException:
            occurrence.status, occurrence.updated_at = "blocked", now
        else:
            dispatch_round(db, occurrence, now)
    return True
