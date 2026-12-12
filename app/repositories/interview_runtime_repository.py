"""Atomic persistence for live interview state transitions."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.enums import InterviewStatus
from app.models.conversation_turn import ConversationTurn
from app.models.interview_session import InterviewSession
from app.models.interview_event import AnswerSubmission, InterviewEvent
from app.models.report import Report
from app.models.evaluation_job import EvaluationJob
from app.core.config import settings
from app.schemas.report import ReportCreate
from app.schemas.interview_runtime_schema import SubmitAnswerRequest


class InterviewRuntimeRepository:
    """Persists a turn and its resulting state as one optimistic transaction."""

    def claim_answer(
        self,
        db: Session,
        interview_session_id: uuid.UUID,
        request: SubmitAnswerRequest,
        fingerprint: str,
    ) -> tuple[uuid.UUID | None, dict | None]:
        interview = db.scalar(select(InterviewSession).where(
            InterviewSession.id == interview_session_id,
        ).with_for_update())
        if interview is None:
            raise HTTPException(404, "Interview session not found.")
        receipt = db.scalar(select(AnswerSubmission).where(
            AnswerSubmission.interview_session_id == interview_session_id,
            AnswerSubmission.request_id == request.submission_id,
        ))
        if receipt is not None:
            if (receipt.question_id, receipt.runtime_version, receipt.answer_digest) != (
                request.question_id, request.runtime_version, fingerprint,
            ):
                raise HTTPException(409, "This submission ID was already used for a different answer.")
            if receipt.response is not None:
                result = receipt.response
                db.commit()
                return None, result

        state = interview.runtime_state_json or {}
        if (
            interview.status != InterviewStatus.IN_PROGRESS or interview.runtime_version != request.runtime_version
            or (state.get("current_question") or {}).get("question_id") != request.question_id
        ):
            raise HTTPException(409, "This question is no longer current. Reconnect before answering.")
        if receipt is None:
            receipt = db.scalar(select(AnswerSubmission).where(
                AnswerSubmission.interview_session_id == interview_session_id,
                AnswerSubmission.runtime_version == request.runtime_version,
            ))
        now = datetime.now(timezone.utc)
        lease_token = uuid.uuid4()
        leased_until = now + timedelta(seconds=settings.sarvam_timeout_seconds + 15)
        if receipt is not None:
            expires = receipt.leased_until
            if expires.tzinfo is None:
                expires = expires.replace(tzinfo=timezone.utc)
            if expires > now:
                raise HTTPException(409, "An answer is still being processed. Retry with the same submission ID.")
            receipt.request_id = request.submission_id
            receipt.answer_digest = fingerprint
            receipt.lease_token = lease_token
            receipt.leased_until = leased_until
        else:
            db.add(AnswerSubmission(
                interview_session_id=interview_session_id, request_id=request.submission_id,
                runtime_version=request.runtime_version, question_id=request.question_id,
                answer_digest=fingerprint, lease_token=lease_token, leased_until=leased_until,
            ))
        db.commit()
        return lease_token, None

    def release_answer(self, db: Session, lease_token: uuid.UUID):
        db.rollback()
        db.execute(update(AnswerSubmission).where(
            AnswerSubmission.lease_token == lease_token,
            AnswerSubmission.response.is_(None),
        ).values(leased_until=datetime.now(timezone.utc)))
        db.commit()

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
            db.add(InterviewEvent(
                interview_session_id=interview_session_id, runtime_version=0, kind="interview.started", detail={},
            ))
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
        receipt_token: uuid.UUID | None = None,
        response: dict[str, Any] | None = None,
        voice_metrics: dict | None = None,
        timings: dict | None = None,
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

            if receipt_token is not None:
                recorded = db.execute(update(AnswerSubmission).where(
                    AnswerSubmission.interview_session_id == interview_session_id,
                    AnswerSubmission.runtime_version == expected_version,
                    AnswerSubmission.lease_token == receipt_token,
                    AnswerSubmission.response.is_(None),
                ).values(response=response)).rowcount
                if recorded != 1:
                    db.rollback()
                    return False
                db.add(InterviewEvent(
                    interview_session_id=interview_session_id, runtime_version=expected_version,
                    kind="answer.committed", detail={
                        "question_id": exchange_json["question_id"], "action": exchange_json["controller_action"],
                        "input_mode": exchange_json["input_mode"], "voice_metrics": voice_metrics or {},
                        "timings": timings or {},
                    },
                ))

            turn = ConversationTurn(
                interview_session_id=interview_session_id,
                turn_number=turn_number,
                exchange_json=exchange_json,
                evaluation_json=None,
            )
            db.add(turn)
            db.flush()

            # Queue answer evaluation in the same transaction as the answer.
            # A committed answer can therefore never be lost without its job.
            db.add(
                EvaluationJob(
                    interview_session_id=interview_session_id,
                    conversation_turn_id=turn.id,
                    job_type="ANSWER_EVALUATION",
                    status="PENDING",
                    idempotency_key=f"answer:{turn.id}",
                    max_attempts=settings.evaluation_job_max_attempts,
                )
            )

            if report is not None:
                self.queue_report(db, report)
            db.commit()
            return True
        except Exception:
            db.rollback()
            raise

    def complete_without_answer(
        self, db: Session, interview_session_id: uuid.UUID, version: int, state: dict, report: ReportCreate | None,
    ) -> bool:
        try:
            updated = db.execute(update(InterviewSession).where(
                InterviewSession.id == interview_session_id,
                InterviewSession.status == InterviewStatus.IN_PROGRESS,
                InterviewSession.runtime_version == version,
            ).values(
                status=InterviewStatus.COMPLETED if report else InterviewStatus.FAILED,
                completed_at=datetime.now(timezone.utc),
                runtime_version=version + 1, runtime_state_json=state,
            )).rowcount
            if updated != 1:
                db.rollback()
                return False
            if report:
                self.queue_report(db, report)
            else:
                db.add(InterviewEvent(
                    interview_session_id=interview_session_id, runtime_version=version,
                    kind="interview.abandoned", detail={},
                ))
            db.commit()
            return True
        except Exception:
            db.rollback()
            raise

    @staticmethod
    def queue_report(db: Session, report: ReportCreate):
        db.add(InterviewEvent(
            interview_session_id=report.interview_session_id, kind="interview.completed", detail={},
        ))
        db.add(Report(
            interview_session_id=report.interview_session_id, overall_score=report.overall_score,
            report_json=report.report_json, pdf_storage_path=report.pdf_storage_path,
        ))
        db.add(EvaluationJob(
            interview_session_id=report.interview_session_id, job_type="FINAL_REPORT", status="PENDING",
            idempotency_key=f"report:{report.interview_session_id}", max_attempts=settings.evaluation_job_max_attempts,
        ))
