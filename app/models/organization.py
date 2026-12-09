from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, String, UniqueConstraint, false, true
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
    )

    slug: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    practice_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())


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
    display_name: Mapped[str | None] = mapped_column(String(120))
    skills: Mapped[str | None] = mapped_column(String(1000))
    professional_url: Mapped[str | None] = mapped_column(String(500))
    education: Mapped[str | None] = mapped_column(String(1200))
    experience: Mapped[str | None] = mapped_column(String(2000))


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
