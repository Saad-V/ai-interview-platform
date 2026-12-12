from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, JSON, String, Text, UniqueConstraint, false, text, true
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base_model import BaseModel


class OrganizationKind(StrEnum):
    ACADEMIC = "academic"
    COMPANY = "company"
    TRAINING = "training"


class OrganizationRole(StrEnum):
    OWNER = "owner"
    ADMINISTRATOR = "administrator"
    COORDINATOR = "coordinator"
    INTERVIEWER = "interviewer"
    VIEWER = "viewer"
    STUDENT = "student"


class Organization(BaseModel):
    __tablename__ = "organizations"
    __table_args__ = (
        CheckConstraint("kind IN ('academic', 'company', 'training')", name="ck_organization_kind"),
        CheckConstraint("deleted_at IS NULL OR NOT active", name="ck_deleted_organization_inactive"),
        UniqueConstraint("student_join_code_digest", name="uq_organization_student_join_code"),
    )

    slug: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    website: Mapped[str | None] = mapped_column(String(500))
    institution_details: Mapped[str | None] = mapped_column(String(2000))
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    practice_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    student_join_code_digest: Mapped[str | None] = mapped_column(String(64))
    student_join_code_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class OrganizationMembership(BaseModel):
    __tablename__ = "organization_memberships"
    __table_args__ = (
        UniqueConstraint("organization_id", "user_id", name="uq_organization_member_user"),
        UniqueConstraint("organization_id", "student_number", name="uq_organization_student_number"),
        CheckConstraint(
            "role IN ('owner', 'administrator', 'coordinator', 'interviewer', 'viewer', 'student')",
            name="ck_organization_member_role",
        ),
        Index("ix_organization_memberships_user_id", "user_id"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    student_number: Mapped[str | None] = mapped_column(String(80))
    department: Mapped[str | None] = mapped_column(String(120))
    semester: Mapped[int | None]
    year_of_study: Mapped[int | None]
    display_name: Mapped[str | None] = mapped_column(String(120))
    skills: Mapped[str | None] = mapped_column(String(1000))
    professional_url: Mapped[str | None] = mapped_column(String(500))
    education: Mapped[str | None] = mapped_column(String(1200))
    experience: Mapped[str | None] = mapped_column(String(2000))


class OrganizationStudent(BaseModel):
    __tablename__ = "organization_students"
    __table_args__ = (
        UniqueConstraint("organization_id", "id", name="uq_student_record_scope"),
        UniqueConstraint("organization_id", "email", name="uq_roster_email"),
        UniqueConstraint("organization_id", "student_number", name="uq_roster_student_number"),
        UniqueConstraint("organization_id", "user_id", name="uq_roster_user"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    email: Mapped[str] = mapped_column(String(320))
    display_name: Mapped[str | None] = mapped_column(String(120))
    student_number: Mapped[str | None] = mapped_column(String(80))
    department: Mapped[str | None] = mapped_column(String(120))
    semester: Mapped[int | None]
    year_of_study: Mapped[int | None]
    graduation_year: Mapped[int | None]
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    source: Mapped[str] = mapped_column(String(20), default="manual")


class OrganizationInvitation(BaseModel):
    __tablename__ = "organization_invitations"
    __table_args__ = (
        Index("ix_organization_invitation_due", "status", "due_at"),
        Index("uq_organization_pending_owner_email", "email", unique=True,
              postgresql_where=text("role = 'owner' AND accepted_at IS NULL"),
              sqlite_where=text("role = 'owner' AND accepted_at IS NULL")),
    )

    organization_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("organizations.id"), index=True)
    invited_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    student_record_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("organization_students.id"))
    campaign_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("campaigns.id"))
    round_invitation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("campaign_invitations.id", name="fk_verification_round_invitation"), index=True,
    )
    email: Mapped[str] = mapped_column(String(320), index=True)
    role: Mapped[str] = mapped_column(String(20))
    registration: Mapped[dict | None] = mapped_column(JSON)
    token_digest: Mapped[str] = mapped_column(String(64), unique=True)
    encrypted_token: Mapped[str | None] = mapped_column(Text)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(24), default="queued")
    provider_message_id: Mapped[str | None] = mapped_column(String(120), unique=True)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(default=0)


class PlatformAdministrator(BaseModel):
    __tablename__ = "platform_administrators"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False, unique=True)


class OrganizationAuditEvent(BaseModel):
    __tablename__ = "organization_audit_events"
    __table_args__ = (Index("ix_organization_audit_events_org_created", "organization_id", "created_at"),)

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"), nullable=False)
    actor_user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    action: Mapped[str] = mapped_column(String(80), nullable=False)
    resource_id: Mapped[uuid.UUID] = mapped_column(nullable=False)


class ResumeSupportGrant(BaseModel):
    __tablename__ = "resume_support_grants"
    __table_args__ = (
        Index("ix_resume_support_grants_lookup", "resume_id", "administrator_user_id", "expires_at"),
    )

    resume_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("resumes.id"), nullable=False)
    administrator_user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("platform_administrators.user_id"), nullable=False)
    approved_by_user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    purpose: Mapped[str] = mapped_column(String(240), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
