import uuid
from datetime import datetime, timedelta, timezone
from pathlib import PurePosixPath
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy import select

from app.api.dependencies import require_owned_interview_session
from app.api.v1.organizations import CurrentUser, Database, PlatformAdmin, commit, record_event, require_staff
from app.models.interview_session import InterviewSession
from app.models.campaign import ResumeVersion
from app.models.job_description import JobDescription
from app.models.organization import Organization, OrganizationRole, ResumeSupportGrant
from app.models.resume import Resume
from app.schemas.organization import StudentResume, SupportGrantCreate, SupportGrantView
from app.services.organization_access import is_platform_admin, require_student_workspace
from app.utils.file_storage import private_document_path

router = APIRouter(tags=["Private documents"])


def document_response(document: Resume | JobDescription | ResumeVersion) -> FileResponse:
    path = private_document_path(document.storage_path)
    if path is None:
        raise HTTPException(404, "Document file not found.")
    original = document.filename if isinstance(document, ResumeVersion) else document.original_filename
    filename = PurePosixPath(original.replace("\\", "/")).name
    return FileResponse(
        path,
        filename=filename or "document",
        media_type="application/octet-stream",
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/student/organizations/{organization_id}/resumes", response_model=list[StudentResume])
def list_student_resumes(organization_id: uuid.UUID, db: Database, user: CurrentUser):
    require_student_workspace(db, organization_id, user.id)
    return db.scalars(select(Resume).join(InterviewSession, InterviewSession.id == Resume.interview_session_id).where(
        InterviewSession.organization_id == organization_id,
        InterviewSession.user_id == user.id,
    ).order_by(Resume.created_at.desc(), Resume.id.desc()).limit(50)).all()


@router.get("/interview-sessions/{session_id}/documents/{kind}")
def download_owned_document(
    kind: str, db: Database, user: CurrentUser,
    interview: Annotated[InterviewSession, Depends(require_owned_interview_session)],
):
    model = {"resume": Resume, "job-description": JobDescription}.get(kind)
    if model is None:
        raise HTTPException(404, "Document not found.")
    document = db.scalar(select(model).where(model.interview_session_id == interview.id))
    if document is None:
        raise HTTPException(404, "Document not found.")
    response = document_response(document)
    if interview.organization_id is not None:
        record_event(db, interview.organization_id, user.id, f"document.{kind}.downloaded", document.id)
        commit(db, "Document access could not be recorded.")
    return response


def institutional_resume(db: Database, organization_id: uuid.UUID, resume_id: uuid.UUID) -> Resume:
    resume = db.scalar(select(Resume).join(InterviewSession, InterviewSession.id == Resume.interview_session_id).where(
        Resume.id == resume_id, InterviewSession.organization_id == organization_id,
    ))
    if resume is None:
        raise HTTPException(404, "Organization resume not found.")
    return resume


@router.post("/organizations/{organization_id}/resumes/{resume_id}/support-grants", response_model=SupportGrantView, status_code=201)
def grant_resume_support(
    organization_id: uuid.UUID, resume_id: uuid.UUID, payload: SupportGrantCreate, db: Database, user: CurrentUser,
):
    require_staff(db, organization_id, user.id, roles={OrganizationRole.OWNER}, lock=True)
    institutional_resume(db, organization_id, resume_id)
    if not is_platform_admin(db, payload.administrator_user_id):
        raise HTTPException(404, "Platform administrator not found.")
    grant = ResumeSupportGrant(
        id=uuid.uuid4(), resume_id=resume_id, administrator_user_id=payload.administrator_user_id,
        approved_by_user_id=user.id, purpose=payload.purpose,
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=payload.duration_minutes),
    )
    db.add(grant)
    record_event(db, organization_id, user.id, "resume_support.granted", grant.id)
    commit(db, "Support grant could not be created.")
    return grant


@router.delete("/organizations/{organization_id}/resumes/{resume_id}/support-grants/{grant_id}", status_code=204)
def revoke_resume_support(
    organization_id: uuid.UUID, resume_id: uuid.UUID, grant_id: uuid.UUID, db: Database, user: CurrentUser,
):
    require_staff(db, organization_id, user.id, roles={OrganizationRole.OWNER}, lock=True)
    institutional_resume(db, organization_id, resume_id)
    grant = db.scalar(select(ResumeSupportGrant).where(
        ResumeSupportGrant.id == grant_id, ResumeSupportGrant.resume_id == resume_id,
    ).with_for_update())
    if grant is None:
        raise HTTPException(404, "Support grant not found.")
    if grant.revoked_at is None:
        grant.revoked_at = datetime.now(timezone.utc)
        record_event(db, organization_id, user.id, "resume_support.revoked", grant.id)
        commit(db, "Support grant could not be revoked.")


@router.get("/platform/resume-support/{grant_id}")
def download_support_resume(grant_id: uuid.UUID, db: Database, admin: PlatformAdmin):
    row = db.execute(
        select(ResumeSupportGrant, Resume, Organization.id)
        .join(Resume, Resume.id == ResumeSupportGrant.resume_id)
        .join(InterviewSession, InterviewSession.id == Resume.interview_session_id)
        .join(Organization, Organization.id == InterviewSession.organization_id)
        .where(
            ResumeSupportGrant.id == grant_id,
            ResumeSupportGrant.administrator_user_id == admin.id,
            ResumeSupportGrant.expires_at > datetime.now(timezone.utc),
            ResumeSupportGrant.revoked_at.is_(None),
            Organization.active.is_(True),
        )
        .with_for_update(of=(ResumeSupportGrant, Organization))
    ).first()
    if row is None:
        raise HTTPException(404, "Active support grant not found.")
    grant, resume, organization_id = row
    response = document_response(resume)
    record_event(db, organization_id, admin.id, "resume_support.downloaded", grant.id)
    commit(db, "Support access could not be recorded.")
    return response
