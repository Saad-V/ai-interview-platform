"""Transactional queue operations for asynchronous evaluations and reports."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import exists, or_, select
from sqlalchemy.orm import Session, aliased

from app.core.config import settings
from app.ai.providers.errors import (
    LLMAuthenticationError,
    LLMConfigurationError,
    LLMOutputTruncatedError,
    LLMQuotaExceededError,
    LLMRequestError,
)
from app.models.evaluation_job import EvaluationJob


ANSWER_JOB = "ANSWER_EVALUATION"
REPORT_JOB = "FINAL_REPORT"

# Repeating these failures with the same request cannot resolve them and
# wastes tokens or repeatedly hits a deterministic configuration problem.
NON_RETRYABLE_JOB_ERRORS = (
    LLMAuthenticationError,
    LLMConfigurationError,
    LLMOutputTruncatedError,
    LLMQuotaExceededError,
    LLMRequestError,
)
PENDING = "PENDING"
PROCESSING = "PROCESSING"
COMPLETED = "COMPLETED"
FAILED = "FAILED"


@dataclass(frozen=True)
class ClaimedEvaluationJob:
    id: uuid.UUID
    interview_session_id: uuid.UUID
    conversation_turn_id: uuid.UUID | None
    job_type: str
    attempts: int
    max_attempts: int


class EvaluationJobRepository:
    def claim_next(self, db: Session) -> ClaimedEvaluationJob | None:
        """Claim one eligible job using SKIP LOCKED; safe across worker processes."""
        now = datetime.now(timezone.utc)
        stale_before = now - timedelta(seconds=settings.evaluation_job_lease_seconds)
        try:
            stale_jobs = (
                db.query(EvaluationJob)
                .filter(
                    EvaluationJob.status == PROCESSING,
                    EvaluationJob.locked_at.is_not(None),
                    EvaluationJob.locked_at < stale_before,
                )
                .all()
            )
            for stale in stale_jobs:
                if stale.attempts >= stale.max_attempts:
                    stale.status = FAILED
                    stale.completed_at = now
                    stale.last_error = "Worker lease expired after the maximum number of attempts."
                else:
                    stale.status = PENDING
                    stale.available_at = now
                    stale.locked_at = None
                    stale.last_error = "Worker lease expired; job returned to the queue."

            answer_job = aliased(EvaluationJob)
            pending_answers_exist = exists(
                select(1).where(
                    answer_job.interview_session_id == EvaluationJob.interview_session_id,
                    answer_job.job_type == ANSWER_JOB,
                    answer_job.status.in_([PENDING, PROCESSING]),
                )
            )
            eligible = db.query(EvaluationJob).filter(
                EvaluationJob.status == PENDING,
                EvaluationJob.available_at <= now,
                or_(EvaluationJob.job_type != REPORT_JOB, ~pending_answers_exist),
            )
            job = (
                eligible.order_by(EvaluationJob.created_at.asc(), EvaluationJob.id.asc())
                .with_for_update(skip_locked=True)
                .first()
            )
            if job is None:
                db.commit()
                return None

            job.status = PROCESSING
            job.attempts += 1
            job.locked_at = now
            db.commit()
            return ClaimedEvaluationJob(
                id=job.id,
                interview_session_id=job.interview_session_id,
                conversation_turn_id=job.conversation_turn_id,
                job_type=job.job_type,
                attempts=job.attempts,
                max_attempts=job.max_attempts,
            )
        except Exception:
            db.rollback()
            raise

    def mark_completed(self, db: Session, job_id: uuid.UUID) -> None:
        job = db.get(EvaluationJob, job_id)
        if job is None:
            return
        job.status = COMPLETED
        job.completed_at = datetime.now(timezone.utc)
        job.locked_at = None
        job.last_error = None
        db.commit()

    def retry_or_fail(self, db: Session, job_id: uuid.UUID, error: Exception) -> None:
        job = db.get(EvaluationJob, job_id)
        if job is None:
            return
        now = datetime.now(timezone.utc)
        job.locked_at = None
        job.last_error = f"{type(error).__name__}: {str(error)}"[:2000]
        retryable = not isinstance(error, NON_RETRYABLE_JOB_ERRORS)
        if retryable and job.attempts < job.max_attempts:
            delay_seconds = min(60, 5 * (2 ** max(job.attempts - 1, 0)))
            job.status = PENDING
            job.available_at = now + timedelta(seconds=delay_seconds)
            job.completed_at = None
        else:
            # In particular, do not resend an identical max-token truncation
            # up to three times. A changed token budget is required to recover.
            job.status = FAILED
            job.completed_at = now
        db.commit()


# A module-level stateless repository is safe to share between worker threads.
evaluation_job_repository = EvaluationJobRepository()
