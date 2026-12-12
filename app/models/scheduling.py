import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, JSON, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base_model import BaseModel


class ProgramSchedule(BaseModel):
    __tablename__ = "program_schedules"
    __table_args__ = (
        ForeignKeyConstraint(["organization_id", "campaign_id"], ["campaigns.organization_id", "campaigns.id"]),
        UniqueConstraint("organization_id", "campaign_id", "id", name="uq_schedule_scope"),
        UniqueConstraint("campaign_id", "request_id", name="uq_schedule_request"),
    )

    organization_id: Mapped[uuid.UUID]
    campaign_id: Mapped[uuid.UUID]
    request_id: Mapped[uuid.UUID]
    rule: Mapped[dict] = mapped_column(JSON)
    paused: Mapped[bool] = mapped_column(default=False)


class ProgramOccurrence(BaseModel):
    __tablename__ = "program_occurrences"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "campaign_id", "schedule_id"],
            ["program_schedules.organization_id", "program_schedules.campaign_id", "program_schedules.id"],
        ),
        UniqueConstraint("organization_id", "campaign_id", "id", name="uq_occurrence_scope"),
        UniqueConstraint("campaign_id", "number", name="uq_program_round_number"),
        Index("ix_program_occurrence_due", "status", "release_at", "closes_at"),
        CheckConstraint("release_at <= opens_at AND opens_at < closes_at", name="ck_round_times"),
    )

    organization_id: Mapped[uuid.UUID]
    campaign_id: Mapped[uuid.UUID]
    schedule_id: Mapped[uuid.UUID]
    number: Mapped[int]
    timezone: Mapped[str] = mapped_column(String(80))
    release_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    opens_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    closes_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reminder_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reminded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fixed: Mapped[bool]
    settings: Mapped[dict] = mapped_column(JSON)
    participant_ids: Mapped[list] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16), default="scheduled")


class RoundCapacity(BaseModel):
    __tablename__ = "round_capacity"
    __table_args__ = (
        Index("ix_round_capacity_org_period", "organization_id", "period"),
        CheckConstraint("remaining >= 0", name="ck_round_capacity_remaining"),
    )

    occurrence_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("program_occurrences.id"), index=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    lot_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("billing_credit_lots.id"))
    period: Mapped[str | None] = mapped_column(String(7))
    remaining: Mapped[int]
    hold_paise: Mapped[int]
    markup_bps: Mapped[int]
    fee_paise: Mapped[int]
