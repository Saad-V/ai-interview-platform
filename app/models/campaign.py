import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, JSON, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base_model import BaseModel


class ResumeVersion(BaseModel):
    __tablename__ = "resume_versions"
    __table_args__ = (
        ForeignKeyConstraint(["organization_id", "student_id"], ["organization_memberships.organization_id", "organization_memberships.user_id"]),
        ForeignKeyConstraint(["organization_id", "student_record_id"], ["organization_students.organization_id", "organization_students.id"]),
        CheckConstraint("student_id IS NOT NULL OR student_record_id IS NOT NULL", name="ck_resume_has_owner"),
        UniqueConstraint("student_record_id", "checksum", name="uq_roster_resume_content"),
        UniqueConstraint("organization_id", "student_id", "id", name="uq_resume_version_scope"),
        UniqueConstraint("organization_id", "student_id", "checksum", name="uq_resume_content"),
    )

    organization_id: Mapped[uuid.UUID]
    student_id: Mapped[uuid.UUID | None]
    student_record_id: Mapped[uuid.UUID | None]
    filename: Mapped[str] = mapped_column(String(255))
    storage_path: Mapped[str] = mapped_column(Text)
    checksum: Mapped[str] = mapped_column(String(64))
    size: Mapped[int]
    source: Mapped[str] = mapped_column(String(20))
    extracted_text: Mapped[str] = mapped_column(Text)
    profile: Mapped[dict | None] = mapped_column(JSON, default=None)
    parsing_status: Mapped[str] = mapped_column(String(20), default="pending")
    preferred: Mapped[bool] = mapped_column(default=False)


class CampaignDescription(BaseModel):
    __tablename__ = "campaign_descriptions"
    __table_args__ = (UniqueConstraint("organization_id", "id", name="uq_campaign_description_scope"),)

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    filename: Mapped[str] = mapped_column(String(255))
    storage_path: Mapped[str] = mapped_column(Text)
    description_text: Mapped[str] = mapped_column(Text)
    analysis_status: Mapped[str] = mapped_column(String(20), default="pending")
    required_skills: Mapped[list] = mapped_column(JSON)
    preferred_skills: Mapped[list] = mapped_column(JSON)


class Campaign(BaseModel):
    __tablename__ = "campaigns"
    __table_args__ = (
        UniqueConstraint("organization_id", "id", name="uq_campaign_scope"),
        ForeignKeyConstraint(["organization_id", "description_id"], ["campaign_descriptions.organization_id", "campaign_descriptions.id"]),
        Index("ix_campaign_org_created", "organization_id", "created_at"),
        CheckConstraint("status IN ('draft', 'active', 'archived')", name="ck_campaign_status"),
        CheckConstraint("max_attempts BETWEEN 1 AND 10", name="ck_campaign_attempt_limit"),
    )

    organization_id: Mapped[uuid.UUID]
    description_id: Mapped[uuid.UUID]
    name: Mapped[str] = mapped_column(String(160))
    company: Mapped[str] = mapped_column(String(160))
    role: Mapped[str] = mapped_column(String(160))
    difficulty: Mapped[str] = mapped_column(String(20))
    duration_minutes: Mapped[int]
    max_attempts: Mapped[int]
    criteria: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="draft")
    participant_ids: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")


class Cohort(BaseModel):
    __tablename__ = "student_cohorts"
    __table_args__ = (UniqueConstraint("organization_id", "name", name="uq_student_cohort_name"),)

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    name: Mapped[str] = mapped_column(String(160))
    definition: Mapped[dict] = mapped_column(JSON)


class Invitation(BaseModel):
    __tablename__ = "campaign_invitations"
    __table_args__ = (
        ForeignKeyConstraint(["organization_id", "campaign_id"], ["campaigns.organization_id", "campaigns.id"]),
        ForeignKeyConstraint(["organization_id", "student_id"], ["organization_memberships.organization_id", "organization_memberships.user_id"]),
        ForeignKeyConstraint(["organization_id", "campaign_id", "occurrence_id"], ["program_occurrences.organization_id", "program_occurrences.campaign_id", "program_occurrences.id"], name="fk_invitation_occurrence"),
        ForeignKeyConstraint(["organization_id", "student_record_id"], ["organization_students.organization_id", "organization_students.id"], name="fk_invitation_roster"),
        UniqueConstraint("occurrence_id", "student_record_id", name="uq_round_invitation_student"),
        Index("uq_legacy_invitation_student", "organization_id", "campaign_id", "student_id", unique=True,
              postgresql_where=text("occurrence_id IS NULL"), sqlite_where=text("occurrence_id IS NULL")),
        CheckConstraint("(occurrence_id IS NULL AND student_id IS NOT NULL) OR (occurrence_id IS NOT NULL AND student_record_id IS NOT NULL)", name="ck_invitation_owner"),
        UniqueConstraint("organization_id", "student_id", "id", name="uq_invitation_scope"),
        Index("ix_invitation_student", "organization_id", "student_id"),
    )

    organization_id: Mapped[uuid.UUID]
    campaign_id: Mapped[uuid.UUID]
    student_id: Mapped[uuid.UUID | None]
    occurrence_id: Mapped[uuid.UUID | None]
    student_record_id: Mapped[uuid.UUID | None]
    encrypted_token: Mapped[str | None] = mapped_column(Text)
    token_digest: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revision: Mapped[int] = mapped_column(default=1)


class CampaignAttempt(BaseModel):
    __tablename__ = "campaign_attempts"
    __table_args__ = (
        ForeignKeyConstraint(["organization_id", "student_id", "invitation_id"], ["campaign_invitations.organization_id", "campaign_invitations.student_id", "campaign_invitations.id"]),
        ForeignKeyConstraint(["organization_id", "student_id", "resume_version_id"], ["resume_versions.organization_id", "resume_versions.student_id", "resume_versions.id"]),
        ForeignKeyConstraint(["organization_id", "description_id"], ["campaign_descriptions.organization_id", "campaign_descriptions.id"]),
        UniqueConstraint("invitation_id", "attempt_number", name="uq_campaign_attempt_number"),
        UniqueConstraint("invitation_id", "request_id", name="uq_campaign_attempt_request"),
    )

    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("interview_sessions.id"), unique=True)
    organization_id: Mapped[uuid.UUID]
    student_id: Mapped[uuid.UUID]
    invitation_id: Mapped[uuid.UUID]
    resume_version_id: Mapped[uuid.UUID]
    description_id: Mapped[uuid.UUID]
    attempt_number: Mapped[int]
    request_id: Mapped[uuid.UUID]
    campaign_settings: Mapped[dict] = mapped_column(JSON)
    match: Mapped[dict] = mapped_column(JSON)
    state: Mapped[str] = mapped_column(String(20), default="started")
    abandoned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
