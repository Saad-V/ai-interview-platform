"""Atomic persistence for live interview state transitions."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.core.enums import InterviewStatus
from app.models.conversation_turn import ConversationTurn
from app.models.interview_session import InterviewSession
from app.models.report import Report
from app.schemas.report import ReportCreate


class InterviewRuntimeRepository:
    """Persists a turn and its resulting state as one optimistic transaction."""

    def start_runtime(
        self,
        db: Session,
        interview_session_id: uuid.UUID,
        runtime_state: dict[str, Any],
    ) -> bool:
        try:
            updated = (
                db.query(InterviewSession)
                .filter(
                    InterviewSession.id == interview_session_id,
                    InterviewSession.status == InterviewStatus.READY,
                    InterviewSession.runtime_state_json.is_(None),
                )
                .update(
                    {
                        InterviewSession.status: InterviewStatus.IN_PROGRESS,
                        InterviewSession.runtime_state_json: runtime_state,
                        InterviewSession.runtime_version: 0,
                    },
                    synchronize_session=False,
                )
            )
            if updated != 1:
                db.rollback()
                return False
            db.commit()
            return True
        except Exception:
            db.rollback()
            raise

    def initialize_legacy_runtime(
        self,
        db: Session,
        interview_session_id: uuid.UUID,
        runtime_state: dict[str, Any],
    ) -> bool:
        """Attach runtime state to an older in-progress session exactly once."""
        try:
            updated = (
                db.query(InterviewSession)
                .filter(
                    InterviewSession.id == interview_session_id,
                    InterviewSession.status == InterviewStatus.IN_PROGRESS,
                    InterviewSession.runtime_state_json.is_(None),
                )
                .update(
                    {
                        InterviewSession.runtime_state_json: runtime_state,
                        InterviewSession.runtime_version: 0,
                    },
                    synchronize_session=False,
                )
            )
            if updated != 1:
                db.rollback()
                return False
            db.commit()
            return True
        except Exception:
            db.rollback()
            raise

    def persist_answer_transition(
        self,
        db: Session,
        *,
        interview_session_id: uuid.UUID,
        expected_version: int,
        next_state: dict[str, Any],
        turn_number: int,
        exchange_json: dict[str, Any],
        completed: bool,
        report: ReportCreate | None = None,
    ) -> bool:
        """Compare-and-set runtime state and insert the answer atomically."""
        try:
            values: dict[Any, Any] = {
                InterviewSession.runtime_state_json: next_state,
                InterviewSession.runtime_version: expected_version + 1,
            }
            if completed:
                values[InterviewSession.status] = InterviewStatus.COMPLETED
                values[InterviewSession.completed_at] = datetime.now(timezone.utc)

            updated = (
                db.query(InterviewSession)
                .filter(
                    InterviewSession.id == interview_session_id,
                    InterviewSession.status == InterviewStatus.IN_PROGRESS,
                    InterviewSession.runtime_version == expected_version,
                )
                .update(values, synchronize_session=False)
            )
            if updated != 1:
                db.rollback()
                return False

            db.add(
                ConversationTurn(
                    interview_session_id=interview_session_id,
                    turn_number=turn_number,
                    exchange_json=exchange_json,
                    evaluation_json=None,
                )
            )
            if report is not None:
                db.add(
                    Report(
                        interview_session_id=report.interview_session_id,
                        overall_score=report.overall_score,
                        report_json=report.report_json,
                        pdf_storage_path=report.pdf_storage_path,
                    )
                )
            db.commit()
            return True
        except Exception:
            db.rollback()
            raise
