from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy import DateTime, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base_model import BaseModel

if TYPE_CHECKING:
    from app.models.interview_session import InterviewSession

class Report(BaseModel):
    __tablename__ = "reports"
    interview_session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey('interview_sessions.id', ondelete="CASCADE"), unique=True, nullable=False)
    overall_score: Mapped[float | None] = mapped_column(nullable=True)
    report_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    pdf_storage_path: Mapped[str] = mapped_column(nullable=True)
    organization_released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    interview_session: Mapped["InterviewSession"] = relationship(back_populates="report")


