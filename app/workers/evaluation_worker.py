"""Durable worker for answer evaluation and final interview reports.

Run as a separate process with ``python -m app.workers.run``. It uses PostgreSQL
row locks with SKIP LOCKED, so multiple worker processes may run concurrently.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Callable

from sqlalchemy import DateTime, cast, func, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.core.enums import InterviewStatus
from app.db.session import session_local
from app.models.conversation_turn import ConversationTurn
from app.models.evaluation_job import EvaluationJob
from app.models.integrations import ReportEmail
from app.models.interview_blueprint import InterviewBlueprint
from app.models.interview_session import InterviewSession
from app.models.report import Report
from app.repositories.evaluation_job_repository import (
    ANSWER_JOB,
    ClaimedEvaluationJob,
    FAILED,
    REPORT_JOB,
    evaluation_job_repository,
)
from app.services.answer_evaluation_service import evaluate_answer
from app.services.report_evidence import build_evidence_report
from app.services.interview_runtime.state import elapsed_seconds
from app.services.usage_meter import UsageScope, session_scope, track_usage

logger = logging.getLogger(__name__)


def _question_for_exchange(blueprint: dict, exchange: dict) -> dict:
    """Resolve main or follow-up turn to its parent question's rubric."""
    question_id = exchange.get("parent_question_id") or exchange.get("question_id")
    for section in blueprint.get("sections", []):
        category = str(section.get("category") or section.get("title") or "SECTION").upper()
        for index, source_question in enumerate(section.get("questions", []), start=1):
            source_id = f"{category}-{index:02d}"
            if source_id != question_id:
                continue
            evaluation_points = source_question.get("evaluation_points")
            if not isinstance(evaluation_points, list) or not evaluation_points:
                raise ValueError(f"Question {source_id} has no evaluation rubric.")
            return {
                "question": str(exchange.get("question") or source_question["question"]),
                "difficulty": exchange.get("difficulty", source_question.get("difficulty", "MEDIUM")),
                "expected_topics": exchange.get("expected_topics") or source_question.get("expected_topics", []),
                "evaluation_points": evaluation_points,
                "role_context": blueprint.get("role_context", {}),
            }
    raise ValueError(f"Could not resolve evaluation rubric for question {question_id!r}.")


def report_projection(db: Session, job: EvaluationJob, *, terminal_failure: bool = False) -> None:
    report = db.scalar(select(Report).where(Report.interview_session_id == job.interview_session_id))
    if report is None:
        if terminal_failure:
            return
        raise ValueError("Pending report record is missing.")
    if (report.report_json or {}).get("report_status") in {"COMPLETED", "PARTIAL", "FAILED"}:
        return
    turns = db.scalars(select(ConversationTurn).where(
        ConversationTurn.interview_session_id == job.interview_session_id,
    ).order_by(ConversationTurn.turn_number)).all()
    failed = db.scalar(select(func.count()).select_from(EvaluationJob).where(
        EvaluationJob.interview_session_id == job.interview_session_id,
        EvaluationJob.job_type == ANSWER_JOB,
        EvaluationJob.status == FAILED,
    ))
    report.report_json = build_evidence_report(turns, failed_jobs=failed, terminal_failure=terminal_failure)
    report.overall_score = report.report_json.get("overall_score")
    if report.report_json.get("report_status") in {"COMPLETED", "PARTIAL"} and db.scalar(
        select(InterviewSession.user_id).where(InterviewSession.id == report.interview_session_id),
    ):
        db.add(ReportEmail(report_id=report.id, due_at=datetime.now(timezone.utc)))


def project_terminal_failure(db: Session, job: EvaluationJob) -> None:
    if job.job_type == REPORT_JOB:
        db.flush()
        report_projection(db, job, terminal_failure=True)


class EvaluationWorker:
    def __init__(
        self,
        session_factory: sessionmaker = session_local,
        *,
        evaluator: Callable = evaluate_answer,
    ) -> None:
        self.session_factory = session_factory
        self.evaluator = evaluator

    def process_one(self) -> bool:
        with self.session_factory() as db:
            job = evaluation_job_repository.claim_next(db, project_terminal_failure)
        if job is None:
            return False

        try:
            if job.job_type == ANSWER_JOB:
                self._process_answer(job)
            elif job.job_type == REPORT_JOB:
                with self.session_factory.begin() as db:
                    current = evaluation_job_repository.lock_claim(db, job)
                    if current is not None:
                        report_projection(db, current)
                        evaluation_job_repository.mark_completed(current)
            else:
                raise ValueError(f"Unsupported evaluation job type: {job.job_type}")
        except Exception as exc:
            logger.warning("Evaluation job %s failed on attempt %s (%s).", job.id, job.attempts, type(exc).__name__)
            with self.session_factory() as db:
                evaluation_job_repository.retry_or_fail(db, job, exc, project_terminal_failure)
        return True

    def _process_answer(self, job: ClaimedEvaluationJob) -> None:
        with self.session_factory() as db:
            turn = db.get(ConversationTurn, job.conversation_turn_id) if job.conversation_turn_id else None
            if turn is None or turn.interview_session_id != job.interview_session_id:
                raise ValueError("Conversation turn for evaluation job is missing.")
            evaluation = turn.evaluation_json
            if evaluation is None:
                exchange = turn.exchange_json or {}
                blueprint = db.scalar(select(InterviewBlueprint).where(
                    InterviewBlueprint.interview_session_id == job.interview_session_id,
                ))
                if blueprint is None:
                    raise ValueError("Interview blueprint required for answer evaluation is missing.")
                question = _question_for_exchange(blueprint.blueprint_json or {}, exchange)
                candidate_answer = str(exchange.get("candidate_answer") or "")
                interview = db.get(InterviewSession, job.interview_session_id)
                usage = session_scope(db, interview, job.job_type) if interview else UsageScope(operation=job.job_type)

        if evaluation is None:
            with track_usage(usage):
                evaluation = self.evaluator(
                    question=question, candidate_answer=candidate_answer, allow_unverified_evidence=True,
                ).model_dump(mode="json")
                evaluation["evidence_policy"] = "TRANSCRIPT_SPANS"

        with self.session_factory.begin() as db:
            current = evaluation_job_repository.lock_claim(db, job)
            if current is None:
                return
            turn = db.get(ConversationTurn, job.conversation_turn_id)
            if turn is None:
                raise ValueError("Conversation turn disappeared before evaluation could be saved.")
            if turn.evaluation_json is None:
                turn.evaluation_json = evaluation
            evaluation_job_repository.mark_completed(current)


def close_expired_interviews():
    from fastapi import HTTPException
    from app.services.interview_service import finish_interview

    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(minutes=10)
    with session_local() as db:
        statement = select(InterviewSession.id).where(
            InterviewSession.status == InterviewStatus.IN_PROGRESS,
            InterviewSession.created_at <= cutoff,
            InterviewSession.runtime_state_json.is_not(None),
        )
        if db.get_bind().dialect.name == "postgresql":
            deadline = cast(InterviewSession.runtime_state_json["started_at"].astext, DateTime(timezone=True))
            deadline += InterviewSession.planned_duration_minutes * text("INTERVAL '1 minute'")
            statement = statement.where(deadline <= now).order_by(deadline, InterviewSession.id)
        ids = db.scalars(statement.limit(100)).all()
    for interview_id in ids:
        with session_local() as db:
            interview = db.get(InterviewSession, interview_id)
            if interview is None or interview.status != InterviewStatus.IN_PROGRESS or not interview.runtime_state_json:
                continue
            if elapsed_seconds(interview.runtime_state_json) < interview.planned_duration_minutes * 60:
                continue
            try:
                finish_interview(db, interview)
            except HTTPException as exc:
                if exc.status_code != 409:
                    raise


def run_worker_forever() -> None:
    worker = EvaluationWorker()
    logger.info("AiiN evaluation worker started.")
    next_expiry_scan = 0.0
    idle_seconds = settings.evaluation_worker_poll_seconds
    while True:
        try:
            if time.monotonic() >= next_expiry_scan:
                next_expiry_scan = time.monotonic() + 15
                close_expired_interviews()
            processed = worker.process_one()
            if processed:
                idle_seconds = settings.evaluation_worker_poll_seconds
            else:
                time.sleep(idle_seconds)
                idle_seconds = min(idle_seconds * 2, max(10, settings.evaluation_worker_poll_seconds))
        except KeyboardInterrupt:
            logger.info("AiiN evaluation worker stopping.")
            break
        except Exception:
            logger.exception("Unexpected evaluation worker loop failure.")
            time.sleep(settings.evaluation_worker_poll_seconds)
