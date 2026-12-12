import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, JSON, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base_model import BaseModel


class InterviewEvent(BaseModel):
    __tablename__ = "interview_events"
    __table_args__ = (
        Index("ix_interview_events_session_created", "interview_session_id", "created_at"),
        Index("ix_interview_events_created_at", "created_at"),
    )

    interview_session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("interview_sessions.id", ondelete="CASCADE"))
    runtime_version: Mapped[int | None]
    kind: Mapped[str] = mapped_column(String(40))
    detail: Mapped[dict] = mapped_column(JSON, default=dict)


class AnswerSubmission(BaseModel):
    __tablename__ = "interview_answer_submissions"
    __table_args__ = (
        UniqueConstraint("interview_session_id", "request_id", name="uq_answer_session_request"),
        UniqueConstraint("interview_session_id", "runtime_version", name="uq_answer_session_version"),
    )

    interview_session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("interview_sessions.id", ondelete="CASCADE"))
    request_id: Mapped[uuid.UUID]
    runtime_version: Mapped[int]
    question_id: Mapped[str] = mapped_column(String(128))
    answer_digest: Mapped[str] = mapped_column(String(64))
    lease_token: Mapped[uuid.UUID]
    leased_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    response: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))


class InterviewSpeechLease(BaseModel):
    __tablename__ = "interview_speech_leases"
    __table_args__ = (UniqueConstraint("interview_session_id", "channel", name="uq_interview_speech_channel"),)

    interview_session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("interview_sessions.id", ondelete="CASCADE"))
    channel: Mapped[str] = mapped_column(String(8))
    owner_token: Mapped[uuid.UUID]
    runtime_version: Mapped[int]
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Limits provider retries for a question even if several clients reconnect.
    starts: Mapped[int] = mapped_column(default=1)
