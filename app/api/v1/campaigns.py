import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import func, select, update

from app.api.v1.documents import document_response
from app.api.v1.organizations import CurrentUser, Database, ROSTER_READERS, commit, record_event, require_staff
from app.core.enums import InterviewDifficulty, InterviewStatus
from app.models.campaign import Campaign, CampaignAttempt, CampaignDescription, Invitation, ResumeVersion
from app.models.integrations import EmailDelivery
from app.models.interview_session import InterviewSession
from app.models.organization import OrganizationMembership, OrganizationRole
from app.services.billing import now_utc, organization_lock
from app.services.campaigns import (
    MAX_DOCUMENT_BYTES, create_campaign_attempt, find_student_invitation, keyword_match, queue_invitation,
    save_resume_version, store_document,
)
from app.services.organization_access import require_student_workspace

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


def campaign_view(campaign):
    return {
        key: getattr(campaign, key) for key in (
            "id", "name", "company", "role", "criteria", "difficulty", "duration_minutes", "max_attempts", "status",
        )
    }


def resume_view(row):
    return {
        key: getattr(row, key) for key in (
            "id", "student_id", "filename", "size", "source", "parsing_status", "preferred", "created_at",
        )
    }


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


def upload_resume(db, organization_id, student_id, file):
    data = file.file.read(MAX_DOCUMENT_BYTES + 1)
    row, path = save_resume_version(db, organization_id, student_id, file.filename or "resume", data, "manual")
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
    enrollable_student(db, organization_id, student_id)
    return upload_resume(db, organization_id, student_id, file)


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
    return [campaign_view(row) for row in db.scalars(select(Campaign).where(Campaign.organization_id == organization_id)
                                                    .order_by(Campaign.created_at.desc()).limit(250))]


@router.get("/organizations/{organization_id}/campaign-students")
def campaign_students(organization_id: uuid.UUID, db: Database, user: CurrentUser):
    require_staff(db, organization_id, user.id, roles=CAMPAIGN_MANAGERS)
    students = db.scalars(select(OrganizationMembership).where(
        OrganizationMembership.organization_id == organization_id, OrganizationMembership.role == OrganizationRole.STUDENT,
        OrganizationMembership.active.is_(True),
    ).order_by(OrganizationMembership.display_name, OrganizationMembership.student_number).limit(1000))
    return [{"id": item.user_id, "name": item.display_name, "number": item.student_number} for item in students]


@router.post("/organizations/{organization_id}/campaigns", status_code=201)
def create_campaign(
    organization_id: uuid.UUID, db: Database, user: CurrentUser, file: Annotated[UploadFile, File()],
    name: Annotated[str, Form(min_length=1, max_length=160)], role: Annotated[str, Form(min_length=1, max_length=160)],
    company: Annotated[str, Form(max_length=160)] = "", criteria: Annotated[str, Form(max_length=4000)] = "",
    duration_minutes: Annotated[int, Form(ge=10, le=120)] = 30, max_attempts: Annotated[int, Form(ge=1, le=10)] = 1,
    difficulty: Annotated[InterviewDifficulty, Form()] = InterviewDifficulty.MEDIUM,
    required_skills: Annotated[str, Form(max_length=2000)] = "", preferred_skills: Annotated[str, Form(max_length=2000)] = "",
):
    require_staff(db, organization_id, user.id, roles=CAMPAIGN_MANAGERS, lock=True)
    description, path = create_description(db, organization_id, file, required_skills, preferred_skills)
    row = Campaign(
        id=uuid.uuid4(), organization_id=organization_id, name=name, company=company, role=role,
        description_id=description.id, criteria=criteria, duration_minutes=duration_minutes, max_attempts=max_attempts,
        difficulty=difficulty.value,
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


@router.patch("/organizations/{organization_id}/campaigns/{campaign_id}")
def edit_campaign(organization_id: uuid.UUID, campaign_id: uuid.UUID, payload: CampaignEdit, db: Database, user: CurrentUser):
    require_staff(db, organization_id, user.id, roles=CAMPAIGN_MANAGERS, lock=True)
    campaign = get_campaign(db, organization_id, campaign_id)
    for key, value in payload.model_dump(mode="json", exclude_none=True).items():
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
    enrolled = set(db.scalars(select(OrganizationMembership.user_id).where(
        OrganizationMembership.organization_id == organization_id, OrganizationMembership.user_id.in_(student_ids),
        OrganizationMembership.active.is_(True), OrganizationMembership.role == OrganizationRole.STUDENT,
    )))
    if enrolled != student_ids:
        raise HTTPException(422, "Every participant must have an active student enrollment in this organization.")
    existing = set(db.scalars(select(Invitation.student_id).where(Invitation.campaign_id == campaign_id, Invitation.student_id.in_(student_ids))))
    for student_id in student_ids - existing:
        invitation = Invitation(
            id=uuid.uuid4(), organization_id=organization_id, campaign_id=campaign_id, student_id=student_id, revision=1,
        )
        db.add(invitation)
        queue_invitation(db, invitation, "invitation", payload.days)
        db.flush([invitation])
    if student_ids - existing:
        record_event(db, organization_id, user.id, "campaign.invitations.queued", campaign.id)
    commit(db, "Invitations could not be created.")
    return {"queued": len(student_ids - existing), "already_exists": len(existing)}


@router.get("/organizations/{organization_id}/campaigns/{campaign_id}/invitations")
def list_invitations(organization_id: uuid.UUID, campaign_id: uuid.UUID, db: Database, user: CurrentUser):
    require_staff(db, organization_id, user.id, roles=CAMPAIGN_MANAGERS)
    get_campaign(db, organization_id, campaign_id)
    invitations = db.scalars(select(Invitation).where(Invitation.campaign_id == campaign_id).limit(500)).all()
    if not invitations:
        return []
    ids = [row.id for row in invitations]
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
    return [{
        "id": item.id, "student_id": item.student_id, "expires_at": item.expires_at, "revoked_at": item.revoked_at,
        "delivery": delivery.get(item.id), "attempts": by_invitation.get(item.id, []),
    } for item in invitations]


@router.post("/organizations/{organization_id}/campaigns/{campaign_id}/invitations/{invitation_id}")
def update_invitation(
    organization_id: uuid.UUID, campaign_id: uuid.UUID, invitation_id: uuid.UUID, payload: InviteOperation,
    db: Database, user: CurrentUser,
):
    require_staff(db, organization_id, user.id, roles=CAMPAIGN_MANAGERS, lock=True)
    campaign = get_campaign(db, organization_id, campaign_id)
    invitation = db.scalar(select(Invitation).where(Invitation.campaign_id == campaign.id, Invitation.id == invitation_id))
    if invitation is None:
        raise HTTPException(404, "Invitation not found.")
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
    attempts = db.scalar(select(func.count()).select_from(CampaignAttempt).where(CampaignAttempt.invitation_id == invitation.id))
    pending = db.execute(select(InterviewSession.id, InterviewSession.status).join(
        CampaignAttempt, CampaignAttempt.session_id == InterviewSession.id,
    ).where(
        CampaignAttempt.invitation_id == invitation.id,
        InterviewSession.status.in_([InterviewStatus.CREATED, InterviewStatus.READY, InterviewStatus.IN_PROGRESS]),
    ).order_by(CampaignAttempt.attempt_number.desc()).limit(1)).first()
    return {
        "campaign": campaign_view(campaign), "organization_id": invitation.organization_id,
        "expires_at": invitation.expires_at, "attempts_remaining": max(0, campaign.max_attempts - attempts),
        "unfinished": {"session_id": pending.id, "status": pending.status} if pending else None,
    }


@router.get("/student/organizations/{organization_id}/invitations")
def my_invitations(organization_id: uuid.UUID, db: Database, user: CurrentUser):
    require_student_workspace(db, organization_id, user.id)
    rows = db.execute(select(Invitation, Campaign).join(Campaign, Campaign.id == Invitation.campaign_id).where(
        Invitation.organization_id == organization_id, Invitation.student_id == user.id,
        Campaign.status == "active", Invitation.revoked_at.is_(None), Invitation.expires_at > now_utc(),
    ).order_by(Invitation.expires_at).limit(100))
    return [{
        "id": invitation.id, "name": campaign.name, "role": campaign.role, "expires_at": invitation.expires_at,
    } for invitation, campaign in rows]


@router.post("/student/invitations/start")
def start_attempt(payload: StartAttempt, db: Database, user: CurrentUser):
    attempt, created = create_campaign_attempt(db, payload.token, user.id, payload.resume_version_id, payload.request_id)
    if created:
        record_event(db, attempt.organization_id, user.id, "campaign.attempt.consent", attempt.id)
        commit(db, "Interview attempt could not be started.")
    return {"session_id": attempt.session_id, "attempt_number": attempt.attempt_number}
