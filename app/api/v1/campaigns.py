import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field, StringConstraints, TypeAdapter, ValidationError
from sqlalchemy import func, select, update

from app.api.v1.documents import document_response
from app.api.v1.organizations import (
    CurrentUser, Database, ROSTER_READERS, academic_roster, commit, record_event, require_staff,
)
from app.api.v1.organizations import find_roster_record
from app.core.enums import InterviewDifficulty, InterviewStatus
from app.models.campaign import Campaign, CampaignAttempt, CampaignDescription, Invitation, ResumeVersion
from app.models.integrations import EmailDelivery
from app.models.interview_session import InterviewSession
from app.models.organization import OrganizationInvitation, OrganizationMembership, OrganizationRole, OrganizationStudent
from app.models.user import User
from app.models.scheduling import ProgramOccurrence, ProgramSchedule
from app.services.billing import now_utc, organization_lock
from app.services.campaigns import (
    MAX_DOCUMENT_BYTES, create_campaign_attempt, find_student_invitation, keyword_match, queue_invitation,
    roster_resume_scope, save_resume_version, store_document,
)
from app.services.organization_access import require_student_workspace
from app.services.identity_invitations import invite_student, renew_invitation

router = APIRouter(tags=["Campaigns and resume versions"])
CAMPAIGN_MANAGERS = ROSTER_READERS | {OrganizationRole.INTERVIEWER}
Token = Annotated[str, StringConstraints(min_length=40, max_length=100)]


class CampaignEdit(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    company: str | None = Field(default=None, max_length=160)
    role: str | None = Field(default=None, min_length=1, max_length=160)
    criteria: str | None = Field(default=None, max_length=4000)
    difficulty: InterviewDifficulty | None = None
    duration_minutes: int | None = Field(default=None, ge=10, le=120)
    max_attempts: int | None = Field(default=None, ge=1, le=10)
    status: Literal["draft", "active", "archived"] | None = None
    participant_ids: list[uuid.UUID] | None = Field(default=None, max_length=2000)


class InviteBatch(BaseModel):
    student_ids: list[uuid.UUID] = Field(min_length=1, max_length=100)
    days: int = Field(default=7, ge=1, le=60)


class InviteOperation(BaseModel):
    operation: Literal["resend", "reminder", "revoke"]
    days: int = Field(default=7, ge=1, le=60)


class InviteToken(BaseModel):
    token: Token


class StartAttempt(InviteToken):
    resume_version_id: uuid.UUID
    request_id: uuid.UUID
    consent: Literal[True]
    consent_version: Literal["voice-assessment-v1"] | None = None


def campaign_view(campaign, *, include_participants=True):
    fields = {
        key: getattr(campaign, key) for key in (
            "id", "name", "company", "role", "criteria", "difficulty", "duration_minutes", "max_attempts", "status",
        )
    }
    if include_participants:
        fields["participant_ids"] = campaign.participant_ids
    return fields


def participant_view(student_id, member, email):
    return {
        "id": student_id, "email": email,
        "name": member.display_name, "number": member.student_number,
        "branch": member.department, "semester": member.semester, "year": member.year_of_study,
    }


def resume_view(row):
    return {"usable": bool(row.extracted_text), **{
        key: getattr(row, key) for key in (
            "id", "student_id", "filename", "size", "source", "parsing_status", "preferred", "created_at",
        )
    }}


def participant_ids_for(db, organization_id, ids):
    selected = {uuid.UUID(str(value)) for value in ids}
    if not selected:
        return []
    available = set(db.scalars(select(OrganizationStudent.id).where(
        OrganizationStudent.id.in_(selected), OrganizationStudent.organization_id == organization_id,
        OrganizationStudent.active.is_(True),
    )))
    if available != selected:
        raise HTTPException(422, "Some selected students are unavailable.")
    return sorted(str(student_id) for student_id in selected)


def get_campaign(db, organization_id, campaign_id):
    campaign = db.scalar(select(Campaign).where(Campaign.organization_id == organization_id, Campaign.id == campaign_id))
    if campaign is None:
        raise HTTPException(404, "Campaign not found.")
    return campaign


def enrollable_student(db, organization_id, student_id):
    if db.scalar(select(OrganizationMembership.id).where(
        OrganizationMembership.organization_id == organization_id, OrganizationMembership.user_id == student_id,
        OrganizationMembership.active.is_(True), OrganizationMembership.role == OrganizationRole.STUDENT,
    )) is None:
        raise HTTPException(404, "Student enrollment not found.")


def scoped_resume(db, organization_id, student_id, version_id):
    version = db.scalar(select(ResumeVersion).where(
        ResumeVersion.organization_id == organization_id, ResumeVersion.student_id == student_id, ResumeVersion.id == version_id,
    ))
    if version is None:
        raise HTTPException(404, "Resume version not found.")
    return version


def upload_resume(db, organization_id, student_id, file, *, record=None):
    data = file.file.read(MAX_DOCUMENT_BYTES + 1)
    row, path = save_resume_version(db, organization_id, student_id, file.filename or "resume", data, "manual",
                                    record=record, defer=record is not None)
    result = resume_view(row)
    try:
        db.flush()
        result = resume_view(row)
        db.commit()
    except Exception:
        db.rollback()
        if path is not None:
            path.unlink(missing_ok=True)
        raise
    return result


@router.post("/organizations/{organization_id}/students/{student_id}/resume-versions", status_code=201)
def upload_student_resume(organization_id: uuid.UUID, student_id: uuid.UUID, db: Database, user: CurrentUser, file: UploadFile):
    require_staff(db, organization_id, user.id, roles=ROSTER_READERS, lock=True)
    record = find_roster_record(db, organization_id, student_id)
    if not record.active:
        raise HTTPException(409, "This roster entry is inactive.")
    return upload_resume(db, organization_id, record.user_id, file, record=record)


@router.get("/organizations/{organization_id}/students/{student_id}/resume-versions/{version_id}/download")
def download_roster_resume(organization_id: uuid.UUID, student_id: uuid.UUID, version_id: uuid.UUID, db: Database, user: CurrentUser):
    require_staff(db, organization_id, user.id, roles=ROSTER_READERS)
    record = find_roster_record(db, organization_id, student_id)
    row = db.scalar(select(ResumeVersion).where(ResumeVersion.id == version_id, *roster_resume_scope(record)))
    if row is None:
        raise HTTPException(404, "Resume version not found.")
    response = document_response(row)
    record_event(db, organization_id, user.id, "resume_version.downloaded", row.id)
    commit(db, "Access could not be recorded.")
    return response


@router.post("/student/organizations/{organization_id}/resume-versions", status_code=201)
def upload_my_resume(organization_id: uuid.UUID, db: Database, user: CurrentUser, file: UploadFile):
    organization_lock(db, organization_id)
    require_student_workspace(db, organization_id, user.id)
    return upload_resume(db, organization_id, user.id, file)


@router.get("/student/organizations/{organization_id}/resume-versions")
def list_my_versions(organization_id: uuid.UUID, db: Database, user: CurrentUser):
    require_student_workspace(db, organization_id, user.id)
    return [resume_view(row) for row in db.scalars(select(ResumeVersion).where(
        ResumeVersion.organization_id == organization_id, ResumeVersion.student_id == user.id,
    ).order_by(ResumeVersion.preferred.desc(), ResumeVersion.created_at.desc()).limit(100))]


@router.put("/student/organizations/{organization_id}/resume-versions/{version_id}/preferred")
def prefer_my_version(organization_id: uuid.UUID, version_id: uuid.UUID, db: Database, user: CurrentUser):
    organization_lock(db, organization_id)
    require_student_workspace(db, organization_id, user.id)
    selected = scoped_resume(db, organization_id, user.id, version_id)
    db.execute(update(ResumeVersion).where(
        ResumeVersion.organization_id == organization_id, ResumeVersion.student_id == user.id,
    ).values(preferred=False))
    selected.preferred = True
    commit(db, "Preferred resume could not be updated.")
    return resume_view(selected)


@router.get("/student/organizations/{organization_id}/resume-versions/{version_id}/download")
def download_my_version(organization_id: uuid.UUID, version_id: uuid.UUID, db: Database, user: CurrentUser):
    require_student_workspace(db, organization_id, user.id)
    row = scoped_resume(db, organization_id, user.id, version_id)
    response = document_response(row)
    record_event(db, organization_id, user.id, "resume_version.downloaded", row.id)
    commit(db, "Access could not be recorded.")
    return response


def skills_from_form(value: str):
    return list({name.strip().casefold(): name.strip()[:80] for name in value.split(",") if name.strip()}.values())[:50]


def create_description(db, organization_id, file, required, preferred):
    filename, path, parsed = store_document(organization_id, file.filename or "description", file.file.read(MAX_DOCUMENT_BYTES + 1))
    description = CampaignDescription(
        id=uuid.uuid4(), organization_id=organization_id, filename=filename, storage_path=str(path),
        description_text=parsed, required_skills=skills_from_form(required), preferred_skills=skills_from_form(preferred),
    )
    db.add(description)
    return description, path


@router.get("/organizations/{organization_id}/campaigns")
def campaigns(organization_id: uuid.UUID, db: Database, user: CurrentUser):
    require_staff(db, organization_id, user.id)
    now = now_utc()
    occurrence = ProgramOccurrence
    open_round = occurrence.status.in_(["scheduled", "blocked", "dispatched"]) & (occurrence.closes_at > now)
    rounds = db.execute(select(
        occurrence.campaign_id, func.count().filter(open_round),
        func.count().filter((occurrence.status == "expired") | ((occurrence.status == "dispatched") & (occurrence.closes_at <= now))),
        func.count().filter(open_round & (occurrence.status != "dispatched") & ProgramSchedule.paused.is_(True)),
    ).join(ProgramSchedule, ProgramSchedule.id == occurrence.schedule_id)
      .where(occurrence.organization_id == organization_id).group_by(occurrence.campaign_id)).all()
    counts = {campaign_id: (upcoming, completed, paused) for campaign_id, upcoming, completed, paused in rounds}
    programs = db.scalars(select(Campaign).where(Campaign.organization_id == organization_id)
                         .order_by(Campaign.created_at.desc()).limit(250))
    return [{
        **campaign_view(row, include_participants=False),
        "upcoming_rounds": upcoming, "completed_rounds": completed,
        "schedule_paused": bool(upcoming and paused == upcoming),
    } for row in programs for upcoming, completed, paused in [counts.get(row.id, (0, 0, 0))]]


@router.get("/organizations/{organization_id}/campaign-students")
def campaign_students(organization_id: uuid.UUID, db: Database, user: CurrentUser):
    require_staff(db, organization_id, user.id, roles=CAMPAIGN_MANAGERS)
    students = db.execute(academic_roster(organization_id).where(OrganizationMembership.active.is_(True))
                          .order_by(OrganizationMembership.display_name, OrganizationMembership.student_number, User.email))
    unlinked = db.scalars(select(OrganizationStudent).where(
        OrganizationStudent.organization_id == organization_id, OrganizationStudent.active.is_(True),
        OrganizationStudent.user_id.is_(None),
    ).order_by(OrganizationStudent.display_name, OrganizationStudent.email))
    return [participant_view(student.user_id, student, student.email) for student in students] + [
        participant_view(record.id, record, record.email) for record in unlinked
    ]


@router.post("/organizations/{organization_id}/campaigns", status_code=201)
def create_campaign(
    organization_id: uuid.UUID, db: Database, user: CurrentUser, file: Annotated[UploadFile, File()],
    name: Annotated[str, Form(min_length=1, max_length=160)], role: Annotated[str, Form(min_length=1, max_length=160)],
    company: Annotated[str, Form(max_length=160)] = "", criteria: Annotated[str, Form(max_length=4000)] = "",
    duration_minutes: Annotated[int, Form(ge=10, le=120)] = 30, max_attempts: Annotated[int, Form(ge=1, le=10)] = 1,
    difficulty: Annotated[InterviewDifficulty, Form()] = InterviewDifficulty.MEDIUM,
    required_skills: Annotated[str, Form(max_length=2000)] = "", preferred_skills: Annotated[str, Form(max_length=2000)] = "",
    participant_ids: Annotated[str, Form(max_length=80002)] = "[]",
):
    require_staff(db, organization_id, user.id, roles=CAMPAIGN_MANAGERS, lock=True)
    try:
        selected = TypeAdapter(Annotated[list[uuid.UUID], Field(max_length=2000)]).validate_json(participant_ids)
    except ValidationError as error:
        raise HTTPException(422, "Select up to 2,000 valid students.") from error
    selected = participant_ids_for(db, organization_id, selected)
    description, path = create_description(db, organization_id, file, required_skills, preferred_skills)
    row = Campaign(
        id=uuid.uuid4(), organization_id=organization_id, name=name, company=company, role=role,
        description_id=description.id, criteria=criteria, duration_minutes=duration_minutes, max_attempts=max_attempts,
        difficulty=difficulty.value, participant_ids=selected,
    )
    try:
        db.flush()
        db.add(row)
        record_event(db, organization_id, user.id, "campaign.created", row.id)
        db.commit()
    except Exception:
        db.rollback()
        path.unlink(missing_ok=True)
        raise
    return campaign_view(row)


@router.get("/organizations/{organization_id}/campaigns/{campaign_id}")
def campaign_detail(organization_id: uuid.UUID, campaign_id: uuid.UUID, db: Database, user: CurrentUser):
    membership = require_staff(db, organization_id, user.id)
    campaign = get_campaign(db, organization_id, campaign_id)
    description = db.get(CampaignDescription, campaign.description_id)
    return {**campaign_view(campaign, include_participants=membership.role in CAMPAIGN_MANAGERS), "description": {
        "filename": description.filename, "required_skills": description.required_skills,
        "preferred_skills": description.preferred_skills,
    }}


@router.patch("/organizations/{organization_id}/campaigns/{campaign_id}")
def edit_campaign(organization_id: uuid.UUID, campaign_id: uuid.UUID, payload: CampaignEdit, db: Database, user: CurrentUser):
    require_staff(db, organization_id, user.id, roles=CAMPAIGN_MANAGERS, lock=True)
    campaign = get_campaign(db, organization_id, campaign_id)
    fields = payload.model_dump(mode="json", exclude_none=True)
    if "participant_ids" in fields:
        fields["participant_ids"] = participant_ids_for(db, organization_id, fields["participant_ids"])
    for key, value in fields.items():
        setattr(campaign, key, value)
    record_event(db, organization_id, user.id, "campaign.updated", campaign.id)
    commit(db, "Campaign could not be updated.")
    return campaign_view(campaign)


@router.post("/organizations/{organization_id}/campaigns/{campaign_id}/duplicate", status_code=201)
def duplicate_campaign(organization_id: uuid.UUID, campaign_id: uuid.UUID, db: Database, user: CurrentUser):
    require_staff(db, organization_id, user.id, roles=CAMPAIGN_MANAGERS, lock=True)
    source = get_campaign(db, organization_id, campaign_id)
    fields = campaign_view(source)
    fields.update(id=uuid.uuid4(), name=source.name[:153] + " (copy)", status="draft")
    clone = Campaign(organization_id=organization_id, description_id=source.description_id, **fields)
    db.add(clone)
    record_event(db, organization_id, user.id, "campaign.duplicated", clone.id)
    commit(db, "Campaign could not be duplicated.")
    return campaign_view(clone)


@router.post("/organizations/{organization_id}/campaigns/{campaign_id}/description", status_code=201)
def replace_description(
    organization_id: uuid.UUID, campaign_id: uuid.UUID, db: Database, user: CurrentUser,
    file: Annotated[UploadFile, File()], required_skills: Annotated[str, Form(max_length=2000)] = "",
    preferred_skills: Annotated[str, Form(max_length=2000)] = "",
):
    require_staff(db, organization_id, user.id, roles=CAMPAIGN_MANAGERS, lock=True)
    campaign = get_campaign(db, organization_id, campaign_id)
    description, path = create_description(db, organization_id, file, required_skills, preferred_skills)
    try:
        db.flush()
        campaign.description_id = description.id
        record_event(db, organization_id, user.id, "campaign.description.updated", description.id)
        db.commit()
    except Exception:
        db.rollback()
        path.unlink(missing_ok=True)
        raise
    return {"id": description.id}


@router.post("/organizations/{organization_id}/campaigns/{campaign_id}/invitations", status_code=201)
def issue_invitations(organization_id: uuid.UUID, campaign_id: uuid.UUID, payload: InviteBatch, db: Database, user: CurrentUser):
    require_staff(db, organization_id, user.id, roles=CAMPAIGN_MANAGERS, lock=True)
    campaign = get_campaign(db, organization_id, campaign_id)
    if campaign.status != "active":
        raise HTTPException(409, "Activate the campaign before inviting students.")
    student_ids = set(payload.student_ids)
    roster_records = db.scalars(select(OrganizationStudent).where(
        OrganizationStudent.organization_id == organization_id, OrganizationStudent.id.in_(student_ids),
        OrganizationStudent.active.is_(True),
    )).all()
    unlinked = [record for record in roster_records if record.user_id is None]
    known_users = (student_ids - {record.id for record in roster_records}) | {
        record.user_id for record in roster_records if record.user_id is not None
    }
    enrolled = set(db.scalars(select(OrganizationMembership.user_id).where(
        OrganizationMembership.organization_id == organization_id, OrganizationMembership.user_id.in_(known_users),
        OrganizationMembership.active.is_(True), OrganizationMembership.role == OrganizationRole.STUDENT,
    )))
    if enrolled != known_users:
        raise HTTPException(422, "Every participant must have an active roster entry in this organization.")
    existing = set(db.scalars(select(Invitation.student_id).where(
        Invitation.campaign_id == campaign_id, Invitation.student_id.in_(known_users), Invitation.occurrence_id.is_(None),
    )))
    existing.update(db.scalars(select(OrganizationStudent.user_id).join(
        OrganizationInvitation, OrganizationInvitation.student_record_id == OrganizationStudent.id,
    ).where(
        OrganizationInvitation.campaign_id == campaign_id, OrganizationStudent.user_id.in_(known_users),
        OrganizationInvitation.round_invitation_id.is_(None),
        OrganizationInvitation.accepted_at.is_(None), OrganizationInvitation.revoked_at.is_(None),
        OrganizationInvitation.expires_at > now_utc(),
    )))
    for student_id in known_users - existing:
        invitation = Invitation(
            id=uuid.uuid4(), organization_id=organization_id, campaign_id=campaign_id, student_id=student_id, revision=1,
        )
        db.add(invitation)
        queue_invitation(db, invitation, "invitation", payload.days)
        db.flush([invitation])
    pending = sum(invite_student(db, record, campaign, user.id, payload.days) for record in unlinked)
    if known_users - existing or pending:
        record_event(db, organization_id, user.id, "campaign.invitations.queued", campaign.id)
    commit(db, "Invitations could not be created.")
    return {"queued": len(known_users - existing) + pending, "already_exists": len(existing) + len(unlinked) - pending}


@router.get("/organizations/{organization_id}/campaigns/{campaign_id}/invitations")
def list_invitations(organization_id: uuid.UUID, campaign_id: uuid.UUID, db: Database, user: CurrentUser):
    require_staff(db, organization_id, user.id, roles=CAMPAIGN_MANAGERS)
    get_campaign(db, organization_id, campaign_id)
    roster = academic_roster(organization_id).subquery()
    invitations = db.execute(select(
        Invitation, roster.c.display_name, roster.c.student_number, roster.c.department,
        roster.c.semester, roster.c.year_of_study, User.email, roster.c.active,
    ).join(User, User.id == Invitation.student_id).outerjoin(roster, roster.c.user_id == Invitation.student_id)
      .where(Invitation.campaign_id == campaign_id, Invitation.occurrence_id.is_(None))
      .order_by(roster.c.display_name, roster.c.student_number, User.email)).all()
    onboarding = db.execute(select(OrganizationInvitation, OrganizationStudent).join(
        OrganizationStudent, OrganizationStudent.id == OrganizationInvitation.student_record_id,
    ).where(OrganizationInvitation.campaign_id == campaign_id, OrganizationInvitation.round_invitation_id.is_(None))).all()
    verified = {record.user_id for invite, record in onboarding if invite.accepted_at}
    ids = select(Invitation.id).where(Invitation.campaign_id == campaign_id, Invitation.occurrence_id.is_(None))
    delivery = dict(db.execute(select(EmailDelivery.invitation_id, EmailDelivery.status).join(
        Invitation, (Invitation.id == EmailDelivery.invitation_id) & (Invitation.revision == EmailDelivery.invitation_revision),
    ).where(EmailDelivery.invitation_id.in_(ids))).all())
    attempts = db.execute(select(CampaignAttempt, InterviewSession.status).join(
        InterviewSession, InterviewSession.id == CampaignAttempt.session_id,
    ).where(CampaignAttempt.invitation_id.in_(ids)).order_by(CampaignAttempt.attempt_number)).all()
    by_invitation = {}
    for attempt, session_status in attempts:
        by_invitation.setdefault(attempt.invitation_id, []).append({
            "attempt": attempt.attempt_number, "status": "abandoned" if attempt.abandoned_at else session_status,
            "match": attempt.match,
        })
    result = []
    for row in invitations:
        item = row.Invitation
        result.append({
            "id": item.id, "student_id": item.student_id, "expires_at": item.expires_at, "revoked_at": item.revoked_at,
            "delivery": delivery.get(item.id) or ("accepted" if item.student_id in verified else None),
            "attempts": by_invitation.get(item.id, []),
            "student": participant_view(item.student_id, row, row.email), "enrolled": row.active is True,
        })
    result.extend({
        "id": invite.id, "student_id": record.user_id or record.id, "student": participant_view(record.user_id or record.id, record, record.email),
        "expires_at": invite.expires_at, "revoked_at": invite.revoked_at, "delivery": invite.status, "attempts": [],
        "enrolled": record.active, "awaiting_verification": True,
    } for invite, record in onboarding if invite.accepted_at is None)
    return result


@router.post("/organizations/{organization_id}/campaigns/{campaign_id}/invitations/{invitation_id}")
def update_invitation(
    organization_id: uuid.UUID, campaign_id: uuid.UUID, invitation_id: uuid.UUID, payload: InviteOperation,
    db: Database, user: CurrentUser,
):
    require_staff(db, organization_id, user.id, roles=CAMPAIGN_MANAGERS, lock=True)
    campaign = get_campaign(db, organization_id, campaign_id)
    invitation = db.scalar(select(Invitation).where(
        Invitation.campaign_id == campaign.id, Invitation.id == invitation_id, Invitation.occurrence_id.is_(None),
    ))
    if invitation is None:
        pending = db.scalar(select(OrganizationInvitation).where(
            OrganizationInvitation.id == invitation_id, OrganizationInvitation.campaign_id == campaign_id,
            OrganizationInvitation.round_invitation_id.is_(None),
            OrganizationInvitation.accepted_at.is_(None),
        ).with_for_update())
        if pending is None:
            raise HTTPException(404, "Invitation not found.")
        if payload.operation == "revoke":
            pending.revoked_at, pending.encrypted_token, pending.status = now_utc(), None, "cancelled"
        else:
            record = db.get(OrganizationStudent, pending.student_record_id)
            if campaign.status != "active" or not record.active or pending.status == "sending":
                raise HTTPException(409, "This invitation cannot be resent right now.")
            if pending.revoked_at and payload.operation == "reminder":
                raise HTTPException(409, "Resend explicitly to reissue a revoked invitation.")
            pending.revoked_at, pending.email = None, record.email
            renew_invitation(pending, payload.days)
        record_event(db, organization_id, user.id, f"campaign.invitation.{payload.operation}", pending.id)
        commit(db, "Invitation could not be updated.")
        return {"status": "revoked" if pending.revoked_at else "queued"}
    if payload.operation == "revoke":
        invitation.revoked_at = now_utc()
    else:
        if campaign.status != "active":
            raise HTTPException(409, "Campaign is inactive.")
        if invitation.revoked_at and payload.operation == "reminder":
            raise HTTPException(409, "Resend explicitly to reissue a revoked invitation.")
        enrollable_student(db, organization_id, invitation.student_id)
        invitation.revision += 1
        queue_invitation(db, invitation, payload.operation, payload.days)
    record_event(db, organization_id, user.id, f"campaign.invitation.{payload.operation}", invitation.id)
    commit(db, "Invitation could not be updated.")
    return {"status": "revoked" if invitation.revoked_at else "queued"}


@router.get("/organizations/{organization_id}/campaigns/{campaign_id}/match/{student_id}/{version_id}")
def preview_match(
    organization_id: uuid.UUID, campaign_id: uuid.UUID, student_id: uuid.UUID, version_id: uuid.UUID,
    db: Database, user: CurrentUser,
):
    require_staff(db, organization_id, user.id, roles=CAMPAIGN_MANAGERS)
    campaign = get_campaign(db, organization_id, campaign_id)
    resume = scoped_resume(db, organization_id, student_id, version_id)
    return keyword_match(resume, db.get(CampaignDescription, campaign.description_id))


@router.post("/student/invitations/open")
def open_invite(payload: InviteToken, db: Database, user: CurrentUser):
    invitation, campaign = find_student_invitation(db, payload.token, user.id)
    occurrence = db.get(ProgramOccurrence, invitation.occurrence_id) if invitation.occurrence_id else None
    settings = campaign_view(campaign, include_participants=False)
    if occurrence:
        settings.update({key: occurrence.settings[key] for key in settings if key in occurrence.settings})
    attempts = db.scalar(select(func.count()).select_from(CampaignAttempt).where(CampaignAttempt.invitation_id == invitation.id))
    pending = db.execute(select(InterviewSession.id, InterviewSession.status).join(
        CampaignAttempt, CampaignAttempt.session_id == InterviewSession.id,
    ).where(
        CampaignAttempt.invitation_id == invitation.id,
        InterviewSession.status.in_([InterviewStatus.CREATED, InterviewStatus.READY, InterviewStatus.IN_PROGRESS]),
    ).order_by(CampaignAttempt.attempt_number.desc()).limit(1)).first()
    return {
        "campaign": settings, "organization_id": invitation.organization_id,
        "expires_at": invitation.expires_at, "attempts_remaining": max(0, settings["max_attempts"] - attempts),
        "round": {"number": occurrence.number, "title": occurrence.settings.get("title"), "opens_at": occurrence.opens_at,
                  "timezone": occurrence.timezone, "preparation": occurrence.settings.get("preparation")} if occurrence else None,
        "unfinished": {"session_id": pending.id, "status": pending.status} if pending else None,
    }


@router.get("/student/organizations/{organization_id}/invitations")
def my_invitations(organization_id: uuid.UUID, db: Database, user: CurrentUser):
    require_student_workspace(db, organization_id, user.id)
    attempts = select(func.count(CampaignAttempt.id)).where(
        CampaignAttempt.invitation_id == Invitation.id,
    ).correlate(Invitation).scalar_subquery()
    rows = db.execute(select(Invitation, Campaign, ProgramOccurrence, attempts).join(
        Campaign, Campaign.id == Invitation.campaign_id,
    ).outerjoin(ProgramOccurrence, ProgramOccurrence.id == Invitation.occurrence_id).where(
        Invitation.organization_id == organization_id, Invitation.student_id == user.id,
        Campaign.status == "active", Invitation.revoked_at.is_(None), Invitation.expires_at > now_utc(),
    ).order_by(func.coalesce(ProgramOccurrence.opens_at, Invitation.expires_at), Invitation.id).limit(100))
    return [{
        "id": invitation.id, "name": occurrence.settings["name"] if occurrence else campaign.name,
        "role": occurrence.settings["role"] if occurrence else campaign.role,
        "company": occurrence.settings["company"] if occurrence else campaign.company,
        "expires_at": invitation.expires_at, "opens_at": occurrence.opens_at if occurrence else None,
        "timezone": occurrence.timezone if occurrence else None, "round_number": occurrence.number if occurrence else None,
        "title": occurrence.settings.get("title") if occurrence else None,
        "preparation": occurrence.settings.get("preparation") if occurrence else None,
        "attempts_remaining": (occurrence.settings["max_attempts"] if occurrence else campaign.max_attempts) - count,
    } for invitation, campaign, occurrence, count in rows if
            count < (occurrence.settings["max_attempts"] if occurrence else campaign.max_attempts)]


@router.post("/student/invitations/start")
def start_attempt(payload: StartAttempt, db: Database, user: CurrentUser):
    attempt, created = create_campaign_attempt(db, payload.token, user.id, payload.resume_version_id, payload.request_id)
    if created:
        record_event(db, attempt.organization_id, user.id, "campaign.attempt.consent", attempt.id)
        if payload.consent_version:
            record_event(db, attempt.organization_id, user.id, f"campaign.attempt.consent.{payload.consent_version}", attempt.id)
        commit(db, "Interview attempt could not be started.")
    return {"session_id": attempt.session_id, "attempt_number": attempt.attempt_number}
