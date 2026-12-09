import hashlib
import re
import uuid
from datetime import timedelta
from pathlib import Path, PurePosixPath

from fastapi import HTTPException
from sqlalchemy import select

from app.core.enums import InterviewStatus
from app.models.campaign import Campaign, CampaignAttempt, CampaignDescription, Invitation, ResumeVersion
from app.models.integrations import EmailDelivery
from app.models.interview_session import InterviewSession
from app.models.job_description import JobDescription
from app.models.resume import Resume
from app.services.billing import aware, now_utc, organization_lock, reserve_attempt
from app.services.document_parser_service import extract_text, validate_document_extension
from app.services.integration_secrets import digest, encrypt, opaque_token
from app.services.organization_access import require_student_workspace
from app.utils import file_storage


MAX_DOCUMENT_BYTES = 10 * 1024 * 1024
MAX_DOCUMENT_CHARACTERS = 50_000


def store_document(organization_id, filename: str, data: bytes):
    name = PurePosixPath(filename.replace("\\", "/")).name[:255]
    if not 0 < len(data) <= MAX_DOCUMENT_BYTES:
        raise HTTPException(413, "Document must contain between 1 byte and 10 MiB.")
    try:
        extension = validate_document_extension(name)
    except ValueError as exc:
        raise HTTPException(422, "Unsupported document format.") from exc
    directory = file_storage.STORAGE_ROOT / "organizations" / str(organization_id)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{uuid.uuid4().hex}{extension}"
    try:
        with path.open("xb") as destination:
            destination.write(data)
        parsed = extract_text(path)
        if len(parsed) > MAX_DOCUMENT_CHARACTERS:
            raise HTTPException(422, "Extracted document exceeds 50,000 characters.")
        return name, path, parsed
    except (OSError, ValueError, RuntimeError, HTTPException) as exc:
        path.unlink(missing_ok=True)
        if isinstance(exc, HTTPException):
            raise
        raise HTTPException(422, "Document could not be read.") from exc


def save_resume_version(db, organization_id, student_id, filename, data, source):
    checksum = hashlib.sha256(data).hexdigest()
    existing = db.scalar(select(ResumeVersion).where(
        ResumeVersion.organization_id == organization_id, ResumeVersion.student_id == student_id,
        ResumeVersion.checksum == checksum,
    ))
    if existing:
        return existing, None
    name, path, parsed = store_document(organization_id, filename, data)
    preferred = db.scalar(select(ResumeVersion.id).where(
        ResumeVersion.organization_id == organization_id, ResumeVersion.student_id == student_id, ResumeVersion.preferred.is_(True),
    ).limit(1)) is None
    version = ResumeVersion(
        id=uuid.uuid4(), organization_id=organization_id, student_id=student_id, filename=name, storage_path=str(path),
        checksum=checksum, size=len(data), source=source, extracted_text=parsed, preferred=preferred,
    )
    db.add(version)
    return version, path


def observed_skills(source: str, skills: list[str]):
    text = source.casefold()
    return [skill for skill in skills if skill.strip() and re.search(r"(?<!\w)" + re.escape(skill.casefold()) + r"(?!\w)", text)]


def keyword_match(resume, description):
    matches = {}
    for name, skills, weight in (
        ("required", description.required_skills, 2), ("preferred", description.preferred_skills, 1),
    ):
        present = observed_skills(resume.extracted_text, skills)
        matches[name] = {"matched": present, "unobserved": [skill for skill in skills if skill not in present], "weight": weight}
    score = sum(len(rule["matched"]) * rule["weight"] for rule in matches.values())
    possible = sum((len(rule["matched"]) + len(rule["unobserved"])) * rule["weight"] for rule in matches.values())
    return {**matches, "score_percent": round(score * 100 / possible) if possible else None, "method": "literal_terms_v1"}


def queue_invitation(db, invitation, kind: str, days: int):
    token = opaque_token()
    invitation.token_digest = digest(token)
    invitation.expires_at = now_utc() + timedelta(days=days)
    invitation.revoked_at = None
    db.add(EmailDelivery(
        organization_id=invitation.organization_id, invitation_id=invitation.id,
        idempotency_key=f"{invitation.id}:{invitation.revision}", kind=kind, encrypted_token=encrypt(token),
        invitation_revision=invitation.revision, due_at=now_utc(),
    ))


def find_student_invitation(db, raw_token, student_id, *, lock=False):
    statement = select(Invitation, Campaign).join(Campaign, Campaign.id == Invitation.campaign_id).where(
        Invitation.token_digest == digest(raw_token),
        Invitation.student_id == student_id,
        Invitation.revoked_at.is_(None),
        Campaign.status == "active",
    )
    if lock:
        statement = statement.with_for_update(of=Invitation)
    row = db.execute(statement).first()
    if row is None or aware(row[0].expires_at) <= now_utc():
        raise HTTPException(404, "Active invitation not found.")
    require_student_workspace(db, row[0].organization_id, student_id)
    return row


def create_campaign_attempt(db, raw_token, student_id, resume_version_id, request_id):
    invitation, _ = find_student_invitation(db, raw_token, student_id)
    organization_lock(db, invitation.organization_id)
    invitation, campaign = find_student_invitation(db, raw_token, student_id, lock=True)
    attempts = db.execute(select(CampaignAttempt, InterviewSession.status).join(
        InterviewSession, InterviewSession.id == CampaignAttempt.session_id,
    ).where(CampaignAttempt.invitation_id == invitation.id).order_by(CampaignAttempt.attempt_number.desc())).all()
    for attempt, status in attempts:
        if attempt.request_id == request_id:
            if attempt.resume_version_id != resume_version_id:
                raise HTTPException(409, "This request already selected a different resume version.")
            return attempt, False
        if attempt.state == "started" and status not in {InterviewStatus.COMPLETED, InterviewStatus.FAILED}:
            raise HTTPException(409, "This invitation already has an unfinished attempt.")
    if len(attempts) >= campaign.max_attempts:
        raise HTTPException(409, "The attempt limit has been reached.")
    resume = db.scalar(select(ResumeVersion).where(
        ResumeVersion.id == resume_version_id, ResumeVersion.organization_id == campaign.organization_id,
        ResumeVersion.student_id == student_id,
    ))
    if resume is None:
        raise HTTPException(404, "Resume version not found.")
    description = db.get(CampaignDescription, campaign.description_id)
    if file_storage.private_document_path(resume.storage_path) is None or file_storage.private_document_path(description.storage_path) is None:
        raise HTTPException(409, "An interview document is unavailable.")
    session = InterviewSession(
        id=uuid.uuid4(), organization_id=campaign.organization_id, user_id=student_id,
        planned_duration_minutes=campaign.duration_minutes, difficulty=campaign.difficulty,
    )
    db.add(session)
    db.flush()
    attempt = CampaignAttempt(
        session_id=session.id, organization_id=campaign.organization_id, student_id=student_id, invitation_id=invitation.id,
        resume_version_id=resume.id, description_id=description.id, request_id=request_id,
        attempt_number=len(attempts) + 1, match=keyword_match(resume, description), campaign_settings={
            "name": campaign.name, "company": campaign.company, "role": campaign.role, "criteria": campaign.criteria,
            "difficulty": campaign.difficulty, "duration_minutes": campaign.duration_minutes, "rubric_version": "rubric-v1",
        },
    )
    db.add_all([
        attempt,
        Resume(
            interview_session_id=session.id, storage_path=resume.storage_path, original_filename=resume.filename,
            file_size=resume.size, mime_type="application/octet-stream", storage_provider="local",
        ),
        JobDescription(
            interview_session_id=session.id, storage_path=description.storage_path, original_filename=description.filename,
            file_size=Path(description.storage_path).stat().st_size, mime_type="application/octet-stream",
            raw_text=description.description_text,
        ),
    ])
    reserve_attempt(db, campaign.organization_id, session.id)
    db.flush()
    return attempt, True
