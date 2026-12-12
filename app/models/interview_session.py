from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, DateTime, Enum, ForeignKey, ForeignKeyConstraint, Index, Integer, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.enums import InterviewDifficulty, InterviewStatus
from app.models.base_model import BaseModel

if TYPE_CHECKING:
    from app.models.job_description import JobDescription
    from app.models.resume import Resume
    from app.models.candidate_profile import CandidateProfile
    from app.models.job_profile import JobProfile
    from app.models.report import Report
    from app.models.interview_blueprint import InterviewBlueprint
    from app.models.conversation_turn import ConversationTurn
    from app.models.user import User

class InterviewSession(BaseModel):
    __tablename__ = "interview_sessions"
    __table_args__ = (
        CheckConstraint("organization_id IS NULL OR user_id IS NOT NULL", name="ck_interview_tenant_has_user"),
        CheckConstraint("experience_rating BETWEEN 1 AND 5", name="ck_interview_experience_rating"),
        ForeignKeyConstraint(
            ["organization_id", "user_id"],
            ["organization_memberships.organization_id", "organization_memberships.user_id"],
            name="fk_interview_organization_member",
        ),
        Index("ix_interview_sessions_organization_user", "organization_id", "user_id"),
    )

    status: Mapped[InterviewStatus] = mapped_column(
        Enum(InterviewStatus), nullable=False, default=InterviewStatus.CREATED
    )
    difficulty: Mapped[InterviewDifficulty] = mapped_column(
        Enum(InterviewDifficulty), nullable=False
    )
    planned_duration_minutes: Mapped[int] = mapped_column(nullable=False)

    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    experience_rating: Mapped[int | None]
    experience_feedback: Mapped[str | None] = mapped_column(String(1000))
    preparation_token: Mapped[uuid.UUID | None] = mapped_column(nullable=True)
    preparation_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    runtime_state_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    runtime_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    organization_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True)

    user: Mapped["User | None"] = relationship(back_populates="interview_sessions")
    resume: Mapped["Resume"] = relationship(back_populates="interview_session", uselist=False, cascade="all, delete-orphan")
    job_description: Mapped["JobDescription"] = relationship(back_populates="interview_session", uselist=False, cascade="all, delete-orphan")
    candidate_profile: Mapped["CandidateProfile"] = relationship(back_populates="interview_session", uselist=False, cascade="all, delete-orphan")
    job_profile: Mapped["JobProfile"] = relationship(back_populates="interview_session", uselist=False, cascade="all, delete-orphan")
    interview_blueprint: Mapped["InterviewBlueprint"] = relationship(back_populates="interview_session", uselist=False, cascade="all, delete-orphan")
    report: Mapped["Report"] = relationship(back_populates="interview_session", uselist=False, cascade="all, delete-orphan")
    conversation_turns: Mapped[list["ConversationTurn"]] = relationship(back_populates="interview_session", cascade="all, delete-orphan")
