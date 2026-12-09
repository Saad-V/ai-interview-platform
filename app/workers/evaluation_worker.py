"""Durable worker for answer evaluation and final interview reports.

Run as a separate process with ``python -m app.workers.run``. It uses PostgreSQL
row locks with SKIP LOCKED, so multiple worker processes may run concurrently.
"""

from __future__ import annotations

import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Callable

from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.core.interview_design import RUBRIC_VERSION, calculate_report_scores
from app.db.session import session_local
from app.models.conversation_turn import ConversationTurn
from app.models.evaluation_job import EvaluationJob
from app.models.interview_blueprint import InterviewBlueprint
from app.models.interview_session import InterviewSession
from app.models.report import Report
from app.repositories.evaluation_job_repository import (
    ANSWER_JOB,
    COMPLETED,
    FAILED,
    REPORT_JOB,
    evaluation_job_repository,
)
from app.services.answer_evaluation_service import evaluate_answer
from app.services.interview_report_service import generate_interview_report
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
            }
    raise ValueError(f"Could not resolve evaluation rubric for question {question_id!r}.")


def _unique_nonempty(values: list[str], limit: int = 5) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        clean = " ".join(str(value).split()).strip()
        key = clean.casefold()
        if clean and key not in seen:
            seen.add(key)
            result.append(clean)
        if len(result) >= limit:
            break
    return result


def build_fallback_narrative(
    turns: list[dict],
) -> dict[str, object]:
    """Build honest, non-empty report sections when narrative generation fails."""
    evaluations = [turn.get("evaluation") for turn in turns if isinstance(turn.get("evaluation"), dict)]
    strengths: list[str] = []
    improvements: list[str] = []

    for evaluation in evaluations:
        strengths.extend(evaluation.get("strengths") or [])
        improvements.extend(evaluation.get("weaknesses") or [])
        improvements.extend(evaluation.get("missing_topics") or [])
        suggested = evaluation.get("suggested_improvement")
        if suggested:
            improvements.append(suggested)

        for criterion in evaluation.get("criteria", []):
            if not isinstance(criterion, dict):
                continue
            maximum = criterion.get("maximum_score") or 0
            score = criterion.get("awarded_score") or 0
            criterion_id = criterion.get("criterion_id")
            if maximum <= 0:
                continue
            ratio = score / maximum
            labels = {
                "ACCURACY": ("Explained relevant technical concepts accurately in evaluated answers.",
                             "Strengthen technical correctness and distinguish similar concepts more precisely."),
                "COVERAGE": ("Addressed several expected aspects of the questions.",
                             "Cover all important parts of each question, including assumptions and edge cases."),
                "REASONING": ("Showed structured reasoning in at least some technical explanations.",
                              "Explain the reasoning behind design choices and discuss trade-offs explicitly."),
                "COMMUNICATION": ("Communicated technical ideas in an understandable way.",
                                  "Structure answers more clearly: context, approach, trade-offs, and outcome."),
            }
            pair = labels.get(criterion_id)
            if pair:
                (strengths if ratio >= 0.75 else improvements).append(pair[0 if ratio >= 0.75 else 1])

    main_count = sum(
        1 for turn in turns
        if (turn.get("exchange") or {}).get("question_type") == "MAIN"
    )
    followup_count = len(turns) - main_count
    turn_label = "turn" if len(turns) == 1 else "turns"
    main_label = "main question" if main_count == 1 else "main questions"
    followup_label = "follow-up" if followup_count == 1 else "follow-ups"

    strengths = _unique_nonempty(strengths)
    improvements = _unique_nonempty(improvements)

    if not strengths:
        strengths = [
            "The transcript records the candidate's responses, but the available automated evaluations did not establish a consistent strength pattern. Review the individual answers for supporting examples."
        ]
    if not improvements:
        improvements = [
            "The available evidence did not establish a recurring technical gap. Further practice should focus on explaining implementation decisions, trade-offs, and concrete outcomes in depth."
        ]

    summary = (
        f"The interview contained {len(turns)} answered {turn_label}, including {main_count} {main_label} "
        f"and {followup_count} {followup_label}. "
        f"{len(evaluations)} answers received automated rubric evaluations. "
        f"The observed strengths were: {'; '.join(strengths[:3])} "
        f"Areas to develop include: {'; '.join(improvements[:3])} "
        "Conclusions are limited to the questions asked and the evidence present in the transcript."
    )
    return {
        "strengths": strengths,
        "areas_for_improvement": improvements,
        "summary": summary[:2300],
    }


class EvaluationWorker:
    def __init__(
        self,
        session_factory: sessionmaker = session_local,
        *,
        evaluator: Callable = evaluate_answer,
        report_generator: Callable = generate_interview_report,
    ) -> None:
        self.session_factory = session_factory
        self.evaluator = evaluator
        self.report_generator = report_generator

    def process_one(self) -> bool:
        claim_db: Session = self.session_factory()
        try:
            job = evaluation_job_repository.claim_next(claim_db)
            usage = None
            if job is not None:
                interview = claim_db.get(InterviewSession, job.interview_session_id)
                usage = session_scope(claim_db, interview, job.job_type) if interview else UsageScope(operation=job.job_type)
        finally:
            claim_db.close()

        if job is None:
            return False

        try:
            with track_usage(usage):
                if job.job_type == ANSWER_JOB:
                    self._process_answer(job.id, job.conversation_turn_id)
                elif job.job_type == REPORT_JOB:
                    self._process_report(job.id, job.interview_session_id)
                else:
                    raise ValueError(f"Unsupported evaluation job type: {job.job_type}")
        except Exception as exc:  # worker boundary: persist failure and keep running
            logger.exception("Evaluation job %s failed on attempt %s.", job.id, job.attempts)
            fail_db: Session = self.session_factory()
            try:
                evaluation_job_repository.retry_or_fail(fail_db, job.id, exc)
                if job.job_type == REPORT_JOB:
                    self._mark_report_failure_if_terminal(fail_db, job.interview_session_id, job.id)
            finally:
                fail_db.close()
        return True

    def _process_answer(self, job_id: uuid.UUID, turn_id: uuid.UUID | None) -> None:
        if turn_id is None:
            raise ValueError("Answer evaluation job is missing its conversation turn ID.")

        read_db: Session = self.session_factory()
        try:
            turn = read_db.get(ConversationTurn, turn_id)
            if turn is None:
                raise ValueError("Conversation turn for evaluation job no longer exists.")
            if turn.evaluation_json is not None:
                evaluation_json = dict(turn.evaluation_json)
            else:
                exchange = dict(turn.exchange_json or {})
                blueprint_record = (
                    read_db.query(InterviewBlueprint)
                    .filter(InterviewBlueprint.interview_session_id == turn.interview_session_id)
                    .first()
                )
                if blueprint_record is None:
                    raise ValueError("Interview blueprint required for answer evaluation is missing.")
                blueprint = dict(blueprint_record.blueprint_json or {})
                question = _question_for_exchange(blueprint, exchange)
                candidate_answer = str(exchange.get("candidate_answer") or "")
                evaluation_json = None
        finally:
            read_db.close()

        if evaluation_json is None:
            evaluation = self.evaluator(
                question=question,
                candidate_answer=candidate_answer,
                allow_unverified_evidence=True,
            )
            evaluation_json = evaluation.model_dump(mode="json")

        write_db: Session = self.session_factory()
        try:
            turn = write_db.get(ConversationTurn, turn_id)
            if turn is None:
                raise ValueError("Conversation turn disappeared before evaluation could be saved.")
            if turn.evaluation_json is None:
                turn.evaluation_json = evaluation_json
            job = write_db.get(EvaluationJob, job_id)
            if job is not None:
                job.status = COMPLETED
                job.completed_at = datetime.now(timezone.utc)
                job.locked_at = None
                job.last_error = None
            write_db.commit()
        except Exception:
            write_db.rollback()
            raise
        finally:
            write_db.close()

    def _process_report(self, job_id: uuid.UUID, session_id: uuid.UUID) -> None:
        read_db: Session = self.session_factory()
        try:
            report = read_db.query(Report).filter(Report.interview_session_id == session_id).first()
            if report is None:
                raise ValueError("Pending report record is missing.")
            existing_status = (report.report_json or {}).get("report_status")
            if existing_status in {"COMPLETED", "PARTIAL", "FAILED"}:
                existing = True
                payload = None
            else:
                existing = False
                blueprint_record = (
                    read_db.query(InterviewBlueprint)
                    .filter(InterviewBlueprint.interview_session_id == session_id)
                    .first()
                )
                if blueprint_record is None:
                    raise ValueError("Interview blueprint required for report generation is missing.")
                blueprint = dict(blueprint_record.blueprint_json or {})
                turns = (
                    read_db.query(ConversationTurn)
                    .filter(ConversationTurn.interview_session_id == session_id)
                    .order_by(ConversationTurn.turn_number.asc())
                    .all()
                )
                answer_jobs = (
                    read_db.query(EvaluationJob)
                    .filter(
                        EvaluationJob.interview_session_id == session_id,
                        EvaluationJob.job_type == ANSWER_JOB,
                    )
                    .all()
                )
                failed_jobs = sum(1 for item in answer_jobs if item.status == FAILED)
                payload = [
                    {
                        "exchange": dict(turn.exchange_json or {}),
                        "evaluation": dict(turn.evaluation_json) if turn.evaluation_json else None,
                    }
                    for turn in turns
                ]
                evaluated_count = sum(1 for item in payload if item["evaluation"] is not None)
                total_turns = len(payload)
                evaluation_status = "COMPLETE" if evaluated_count == total_turns and not failed_jobs else "PARTIAL"
        finally:
            read_db.close()

        if not existing:
            narrative_source = "MODEL"
            try:
                narrative = self.report_generator(
                    blueprint=blueprint,
                    conversation_turns=payload,
                )
                narrative_data = narrative.model_dump()
            except Exception as exc:
                logger.warning(
                    "Narrative generation failed for completed interview %s; using deterministic fallback (%s).",
                    session_id,
                    type(exc).__name__,
                )
                narrative_data = build_fallback_narrative(payload)
                narrative_source = "DETERMINISTIC_FALLBACK"

            evaluations = [item["evaluation"] for item in payload if item.get("evaluation")]
            unverified_evidence_count = sum(
                1
                for evaluation in evaluations
                for criterion in (evaluation.get("criteria") or [])
                if isinstance(criterion, dict) and not criterion.get("evidence_verified", False)
            )
            scores = None
            if evaluation_status == "COMPLETE" and len(evaluations) == total_turns:
                try:
                    scores = calculate_report_scores(evaluations)
                except ValueError:
                    logger.exception("Could not aggregate answer scores for session %s.", session_id)
                    evaluation_status = "PARTIAL"

            report_summary = str(narrative_data["summary"]).strip()
            if failed_jobs:
                failure_note = (
                    f" Automated scoring could not be completed for {failed_jobs} "
                    f"of {total_turns} answers; numeric totals are therefore omitted "
                    "and this is a partial assessment."
                )
                available_summary_chars = max(0, 2400 - len(failure_note))
                report_summary = (
                    report_summary[:available_summary_chars].rstrip() + failure_note
                )

            report_data = {
                "rubric_version": RUBRIC_VERSION if scores else None,
                "overall_score": scores["overall_score"] if scores else None,
                "technical_score": scores["technical_score"] if scores else None,
                "communication_score": scores["communication_score"] if scores else None,
                "total_awarded_score": scores["total_awarded_score"] if scores else None,
                "total_maximum_score": scores["total_maximum_score"] if scores else None,
                "question_count": total_turns,
                "strengths": narrative_data["strengths"],
                "areas_for_improvement": narrative_data["areas_for_improvement"],
                "summary": report_summary,
                "recommendation": "",
                "report_status": "COMPLETED" if evaluation_status == "COMPLETE" else "PARTIAL",
                "evaluation_status": evaluation_status,
                "evaluated_answer_count": evaluated_count,
                "failed_answer_count": failed_jobs,
                "unverified_evidence_count": unverified_evidence_count,
                "narrative_source": narrative_source,
            }

            write_db: Session = self.session_factory()
            try:
                report = write_db.query(Report).filter(Report.interview_session_id == session_id).first()
                if report is None:
                    raise ValueError("Report record disappeared before finalization.")
                report.overall_score = report_data["overall_score"]
                report.report_json = report_data
                job = write_db.get(EvaluationJob, job_id)
                if job is not None:
                    job.status = COMPLETED
                    job.completed_at = datetime.now(timezone.utc)
                    job.locked_at = None
                    job.last_error = None
                write_db.commit()
            except Exception:
                write_db.rollback()
                raise
            finally:
                write_db.close()
        else:
            done_db: Session = self.session_factory()
            try:
                job = done_db.get(EvaluationJob, job_id)
                if job is not None:
                    job.status = COMPLETED
                    job.completed_at = datetime.now(timezone.utc)
                    job.locked_at = None
                    job.last_error = None
                done_db.commit()
            finally:
                done_db.close()

    @staticmethod
    def _mark_report_failure_if_terminal(db: Session, session_id: uuid.UUID, job_id: uuid.UUID) -> None:
        job = db.get(EvaluationJob, job_id)
        if job is None or job.status != FAILED:
            return
        report = db.query(Report).filter(Report.interview_session_id == session_id).first()
        if report is None:
            return
        turns = (
            db.query(ConversationTurn)
            .filter(ConversationTurn.interview_session_id == session_id)
            .order_by(ConversationTurn.turn_number.asc())
            .all()
        )
        turn_payload = [
            {
                "exchange": dict(turn.exchange_json or {}),
                "evaluation": dict(turn.evaluation_json) if turn.evaluation_json else None,
            }
            for turn in turns
        ]
        fallback = build_fallback_narrative(turn_payload)
        report.report_json = {
            **(report.report_json or {}),
            "report_status": "FAILED",
            "evaluation_status": "PARTIAL",
            "question_count": len(turn_payload),
            "evaluated_answer_count": sum(
                1 for item in turn_payload if item["evaluation"] is not None
            ),
            "strengths": fallback["strengths"],
            "areas_for_improvement": fallback["areas_for_improvement"],
            "summary": (
                f"{fallback['summary']} The report worker could not complete all processing; "
                "this fallback is based only on the transcript and evaluations available."
            )[:2400],
            "narrative_source": "DETERMINISTIC_FALLBACK",
        }
        db.commit()


def run_worker_forever() -> None:
    worker = EvaluationWorker()
    logger.info("AiiN evaluation worker started.")
    while True:
        try:
            processed = worker.process_one()
            if not processed:
                time.sleep(settings.evaluation_worker_poll_seconds)
        except KeyboardInterrupt:
            logger.info("AiiN evaluation worker stopping.")
            break
        except Exception:
            logger.exception("Unexpected evaluation worker loop failure.")
            time.sleep(settings.evaluation_worker_poll_seconds)
