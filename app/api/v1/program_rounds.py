import uuid
from collections import Counter
from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.api.v1.campaigns import CAMPAIGN_MANAGERS, InviteToken, get_campaign
from app.api.v1.integrations import email_origin
from app.api.v1.organizations import CurrentUser, Database, commit, record_event, require_staff
from app.core.enums import InterviewDifficulty
from app.models.campaign import CampaignAttempt, Invitation
from app.models.integrations import EmailDelivery
from app.models.organization import OrganizationInvitation, OrganizationRole
from app.models.scheduling import ProgramOccurrence, ProgramSchedule
from app.services.billing import aware, now_utc, organization_lock
from app.services.integration_secrets import cipher, digest, encrypt, opaque_token
from app.services.program_rounds import (
    cancel_queued_deliveries, close_round, eligible_records, planned_dates, queue_round_email, queue_round_reminders,
    round_configuration, staged_round_invitation,
)
from app.services.round_capacity import release_round, release_round_slots, reserve_round

router = APIRouter(tags=["Program rounds"])
PROGRAM = "/organizations/{organization_id}/campaigns/{campaign_id}"


class RoundOverrides(BaseModel):
    title: str | None = Field(default=None, max_length=160)
    difficulty: InterviewDifficulty | None = None
    duration_minutes: int | None = Field(default=None, ge=10, le=120)
    max_attempts: int | None = Field(default=None, ge=1, le=10)
    criteria: str | None = Field(default=None, max_length=4000)
    preparation: str | None = Field(default=None, max_length=2000)


class RoundOptions(BaseModel):
    timezone: str = Field(min_length=1, max_length=80)
    window_minutes: int = Field(default=1440, ge=10, le=43200)
    release_lead_minutes: int = Field(default=0, ge=0, le=43200)
    reminder_lead_minutes: int = Field(default=0, ge=0, le=43200)
    fixed: bool = False
    participant_ids: list[uuid.UUID] | None = Field(default=None, min_length=1, max_length=2000)
    overrides: RoundOverrides = Field(default_factory=RoundOverrides)


class ScheduleInput(RoundOptions):
    request_id: uuid.UUID
    cadence: Literal["once", "weekly", "fortnightly", "monthly", "custom"]
    first_at: datetime | None = None
    round_count: int = Field(default=1, ge=1, le=52)
    custom_dates: list[datetime] = Field(default_factory=list, max_length=52)


class RoundEdit(RoundOptions):
    starts_at: datetime


class SchedulePause(BaseModel):
    paused: bool


class DeliveryAction(BaseModel):
    operation: Literal["cancel", "remind", "resend", "revoke"]
    invitation_id: uuid.UUID | None = None


def recipients(db, campaign, selection):
    ids = set(selection if selection is not None else (uuid.UUID(value) for value in campaign.participant_ids))
    if not ids:
        raise HTTPException(422, "Choose at least one roster student.")
    if len(eligible_records(db, campaign.organization_id, ids)) != len(ids):
        raise HTTPException(422, "Some selected students no longer have an active, eligible roster entry.")
    return ids


def last_delivery(db, invitation_ids):
    rows = db.scalars(select(EmailDelivery).where(
        EmailDelivery.invitation_id.in_(invitation_ids), EmailDelivery.kind != "reminder",
    ).order_by(EmailDelivery.invitation_revision, EmailDelivery.created_at))
    return {row.invitation_id: row for row in rows}


def show_round(row, invitations=(), deliveries=None):
    deliveries = deliveries or {}
    states = Counter(
        deliveries[invitation.id].status if invitation.id in deliveries else "pending" for invitation in invitations
    )
    failures = sum(states[state] for state in ("failed", "bounced", "uncertain", "complained"))
    return {
        "id": row.id, "schedule_id": row.schedule_id, "number": row.number, "timezone": row.timezone, "status": row.status,
        "release_at": row.release_at, "opens_at": row.opens_at, "closes_at": row.closes_at, "reminder_at": row.reminder_at,
        "reminded_at": row.reminded_at, "fixed": row.fixed, "settings": row.settings, "participant_ids": row.participant_ids,
        "generated": len(invitations), "delivery": states,
        "delivery_failure": ("total" if failures == len(invitations) else "partial") if failures else None,
        "invitations": [
            {"id": item.id, "student_record_id": item.student_record_id,
             "status": "revoked" if item.revoked_at else deliveries[item.id].status if item.id in deliveries else "pending"}
            for item in invitations
        ],
    }


def scoped_round(db, campaign_id, occurrence_id):
    occurrence = db.get(ProgramOccurrence, occurrence_id)
    if not occurrence or occurrence.campaign_id != campaign_id:
        raise HTTPException(404, "Round not found.")
    return occurrence


def build_schedule(db, campaign, payload):
    schedule = ProgramSchedule(
        id=uuid.uuid4(), organization_id=campaign.organization_id, campaign_id=campaign.id,
        request_id=payload.request_id, rule=payload.model_dump(mode="json", exclude={"request_id"}),
    )
    db.add(schedule)
    db.flush()
    offset = db.scalar(select(func.coalesce(func.max(ProgramOccurrence.number), 0)).where(
        ProgramOccurrence.campaign_id == campaign.id,
    ))
    ids = recipients(db, campaign, payload.participant_ids)
    now = now_utc()
    rounds = []
    for number, starts in enumerate(planned_dates(payload), start=offset + 1):
        row = ProgramOccurrence(
            id=uuid.uuid4(), organization_id=campaign.organization_id, campaign_id=campaign.id,
            schedule_id=schedule.id, number=number,
            **round_configuration(campaign, payload, starts, ids, now),
        )
        db.add(row)
        db.flush()
        rounds.append(row)
    return schedule, rounds


@router.get(PROGRAM + "/rounds")
def list_rounds(organization_id: uuid.UUID, campaign_id: uuid.UUID, db: Database, user: CurrentUser):
    require_staff(db, organization_id, user.id, roles=CAMPAIGN_MANAGERS)
    get_campaign(db, organization_id, campaign_id)
    schedules = db.scalars(select(ProgramSchedule).where(ProgramSchedule.campaign_id == campaign_id)).all()
    rounds = db.scalars(select(ProgramOccurrence).where(ProgramOccurrence.campaign_id == campaign_id)
                        .order_by(ProgramOccurrence.number)).all()
    invitations = db.scalars(select(Invitation).where(Invitation.occurrence_id.in_([row.id for row in rounds]))).all()
    by_round = {}
    for invitation in invitations:
        by_round.setdefault(invitation.occurrence_id, []).append(invitation)
    deliveries = last_delivery(db, [item.id for item in invitations])
    return {
        "schedules": [{"id": row.id, "rule": row.rule, "paused": row.paused} for row in schedules],
        "rounds": [show_round(row, by_round.get(row.id, []), deliveries) for row in rounds],
    }


@router.post(PROGRAM + "/schedules/preview")
def preview_schedule(organization_id: uuid.UUID, campaign_id: uuid.UUID, payload: ScheduleInput, db: Database, user: CurrentUser):
    require_staff(db, organization_id, user.id, roles=CAMPAIGN_MANAGERS, lock=True)
    campaign = get_campaign(db, organization_id, campaign_id)
    transaction = db.begin_nested()
    try:
        # A preview runs the same capacity allocation as a real schedule and rolls it back.
        _, rounds = build_schedule(db, campaign, payload.model_copy(update={"request_id": uuid.uuid4()}))
        preview = [show_round(row) for row in rounds]
        capacity = sum(len(row.participant_ids) * row.settings["max_attempts"] for row in rounds)
        try:
            for row in rounds:
                reserve_round(db, row)
        except HTTPException as error:
            if error.status_code != 402:
                raise
            return {"rounds": preview, "capacity": capacity, "available": False, "reason": error.detail}
        return {"rounds": preview, "capacity": capacity, "available": True, "reason": None}
    finally:
        transaction.rollback()


@router.post(PROGRAM + "/schedules", status_code=201)
def create_schedule(organization_id: uuid.UUID, campaign_id: uuid.UUID, payload: ScheduleInput, db: Database, user: CurrentUser):
    require_staff(db, organization_id, user.id, roles=CAMPAIGN_MANAGERS, lock=True)
    campaign = get_campaign(db, organization_id, campaign_id)
    previous = db.scalar(select(ProgramSchedule).where(
        ProgramSchedule.campaign_id == campaign_id, ProgramSchedule.request_id == payload.request_id,
    ))
    if previous:
        if previous.rule != payload.model_dump(mode="json", exclude={"request_id"}):
            raise HTTPException(409, "This scheduling request was already used with different settings.")
        return {"id": previous.id}
    if campaign.status != "active":
        raise HTTPException(409, "Activate the program before scheduling rounds.")
    if not email_origin():
        raise HTTPException(503, "Configure the public application URL and outgoing email before scheduling rounds.")
    cipher()
    schedule, rounds = build_schedule(db, campaign, payload)
    for row in rounds:
        reserve_round(db, row)
    record_event(db, organization_id, user.id, "program.schedule.created", schedule.id)
    commit(db, "The schedule could not be saved.")
    return {"id": schedule.id}


@router.patch(PROGRAM + "/schedules/{schedule_id}")
def pause_schedule(organization_id: uuid.UUID, campaign_id: uuid.UUID, schedule_id: uuid.UUID, payload: SchedulePause,
                   db: Database, user: CurrentUser):
    require_staff(db, organization_id, user.id, roles=CAMPAIGN_MANAGERS, lock=True)
    get_campaign(db, organization_id, campaign_id)
    schedule = db.get(ProgramSchedule, schedule_id)
    if not schedule or schedule.campaign_id != campaign_id:
        raise HTTPException(404, "Schedule not found.")
    if schedule.paused == payload.paused:
        return {"paused": schedule.paused}
    schedule.paused = payload.paused
    record_event(db, organization_id, user.id, "program.schedule.paused" if payload.paused else "program.schedule.resumed", schedule.id)
    commit(db, "The schedule could not be updated.")
    return {"paused": schedule.paused}


@router.put(PROGRAM + "/rounds/{occurrence_id}")
def update_round(organization_id: uuid.UUID, campaign_id: uuid.UUID, occurrence_id: uuid.UUID, payload: RoundEdit,
                 db: Database, user: CurrentUser):
    require_staff(db, organization_id, user.id, roles=CAMPAIGN_MANAGERS, lock=True)
    campaign = get_campaign(db, organization_id, campaign_id)
    row = scoped_round(db, campaign_id, occurrence_id)
    now = now_utc()
    if row.status not in {"scheduled", "blocked"} or aware(row.closes_at) <= now:
        raise HTTPException(409, "Only upcoming rounds whose invitations have not been generated can be edited.")
    ids = recipients(db, campaign, payload.participant_ids or [uuid.UUID(value) for value in row.participant_ids])
    configuration = round_configuration(campaign, payload, payload.starts_at, ids, now, previous=row.settings)
    previous = {key: getattr(row, key) for key in configuration}
    for key in ("opens_at", "closes_at", "release_at", "reminder_at"):
        if previous[key] is not None:
            previous[key] = aware(previous[key])
    if previous == configuration:
        return show_round(row)
    release_round(db, row)
    for key, value in configuration.items():
        setattr(row, key, value)
    row.status = "scheduled"
    reserve_round(db, row)
    record_event(db, organization_id, user.id, "program.round.updated", row.id)
    commit(db, "The round could not be updated.")
    return show_round(row)


@router.post(PROGRAM + "/rounds/{occurrence_id}/delivery")
def round_delivery(organization_id: uuid.UUID, campaign_id: uuid.UUID, occurrence_id: uuid.UUID, payload: DeliveryAction,
                   db: Database, user: CurrentUser):
    require_staff(db, organization_id, user.id, roles=CAMPAIGN_MANAGERS, lock=True)
    get_campaign(db, organization_id, campaign_id)
    occurrence = scoped_round(db, campaign_id, occurrence_id)
    now = now_utc()
    count = 0
    if payload.operation == "cancel":
        if occurrence.status in {"cancelled", "expired"}:
            return {"queued": 0}
        close_round(db, occurrence, "cancelled", now)
    elif occurrence.status != "dispatched" or aware(occurrence.closes_at) <= now:
        raise HTTPException(409, "Email actions are available for dispatched rounds before the deadline.")
    elif payload.operation == "remind":
        if not occurrence.reminded_at:
            count = queue_round_reminders(db, occurrence, now)
    elif payload.operation == "revoke":
        item = db.get(Invitation, payload.invitation_id) if payload.invitation_id else None
        if not item or item.occurrence_id != occurrence.id:
            raise HTTPException(404, "Round invitation not found.")
        if not item.revoked_at:
            used = db.scalar(select(func.count()).select_from(CampaignAttempt).where(CampaignAttempt.invitation_id == item.id))
            release_round_slots(db, occurrence, occurrence.settings["max_attempts"] - used, f"{item.id}:revoke")
            item.revoked_at, item.encrypted_token = now, None
            cancel_queued_deliveries(db, [item.id], now)
    else:
        invitations = db.scalars(select(Invitation).where(Invitation.occurrence_id == occurrence.id)).all()
        if payload.invitation_id:
            invitations = [item for item in invitations if item.id == payload.invitation_id]
        deliveries = last_delivery(db, [item.id for item in invitations])
        for item in invitations:
            delivery = deliveries.get(item.id)
            if delivery and delivery.status in {"failed", "bounced", "uncertain"} and not item.revoked_at:
                item.revision += 1
                queue_round_email(db, item, "resend", now, f"resend:{item.revision}")
                count += 1
    record_event(db, organization_id, user.id, f"program.round.{payload.operation}", occurrence.id)
    commit(db, "The round action could not be saved.")
    return {"queued": count}


@router.post("/student/rounds/preview")
def invite_preview(payload: InviteToken, response: Response, db: Database):
    response.headers["Cache-Control"] = "private, no-store"
    _, occurrence, _, organization = staged_round_invitation(db, payload.token)
    return {
        "organization": organization.name, "number": occurrence.number, "timezone": occurrence.timezone,
        "opens_at": occurrence.opens_at, "closes_at": occurrence.closes_at,
        **{key: occurrence.settings.get(key) for key in ("name", "company", "role", "title", "duration_minutes", "preparation")},
    }


@router.post("/student/rounds/verify", status_code=202)
def request_verification(payload: InviteToken, response: Response, db: Database):
    response.headers["Cache-Control"] = "private, no-store"
    invitation, _, _, _ = staged_round_invitation(db, payload.token)
    organization_lock(db, invitation.organization_id)
    invitation, occurrence, record, _ = staged_round_invitation(db, payload.token)
    if not email_origin():
        raise HTTPException(503, "Email verification is temporarily unavailable.")
    now = now_utc()
    recent = db.scalar(select(OrganizationInvitation.id).where(
        OrganizationInvitation.round_invitation_id == invitation.id,
        OrganizationInvitation.due_at > now - timedelta(minutes=1),
        OrganizationInvitation.revoked_at.is_(None),
        OrganizationInvitation.status.not_in(["failed", "bounced", "cancelled"]),
    ).limit(1))
    if recent:
        return {"queued": True}
    hourly = db.scalar(select(func.count()).select_from(OrganizationInvitation).where(
        OrganizationInvitation.round_invitation_id == invitation.id,
        OrganizationInvitation.created_at > now - timedelta(hours=1),
    ))
    if hourly >= 6:
        raise HTTPException(429, "Too many verification emails were requested. Try again later.")
    token = opaque_token()
    db.add(OrganizationInvitation(
        organization_id=occurrence.organization_id, campaign_id=occurrence.campaign_id, student_record_id=record.id,
        round_invitation_id=invitation.id, email=record.email, role=OrganizationRole.STUDENT,
        token_digest=digest(token), encrypted_token=encrypt(token), due_at=now,
        expires_at=min(aware(invitation.expires_at), now + timedelta(minutes=15)),
    ))
    commit(db, "Verification could not be requested.")
    return {"queued": True}
