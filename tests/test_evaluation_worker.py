from __future__ import annotations

import pytest

from app.ai.schemas import AnswerEvaluationSchema, CriterionEvaluationSchema, InterviewReportNarrativeSchema
from app.core.interview_design import RubricCriterionId
from app.services.answer_evaluation_service import evaluate_answer
from app.services import answer_evaluation_service
from app.workers.evaluation_worker import _question_for_exchange


def _blueprint() -> dict:
    return {
        "sections": [
            {
                "category": "TECHNICAL",
                "title": "Technical",
                "questions": [
                    {
                        "question": "Explain interrupts.",
                        "difficulty": "MEDIUM",
                        "expected_topics": ["ISR", "latency"],
                        "evaluation_points": [
                            {
                                "criterion_id": item.value,
                                "criterion": item.value.title(),
                                "description": f"Assess {item.value.lower()}.",
                                "max_score": maximum,
                            }
                            for item, maximum in [
                                (RubricCriterionId.ACCURACY, 4),
                                (RubricCriterionId.COVERAGE, 2),
                                (RubricCriterionId.REASONING, 2),
                                (RubricCriterionId.COMMUNICATION, 2),
                            ]
                        ],
                    }
                ],
            }
        ]
    }


def _evaluation(evidence: str) -> AnswerEvaluationSchema:
    return AnswerEvaluationSchema(
        criteria=[
            CriterionEvaluationSchema(
                criterion_id=criterion_id,
                awarded_score=score,
                evidence=evidence,
            )
            for criterion_id, score in [
                (RubricCriterionId.ACCURACY, 3),
                (RubricCriterionId.COVERAGE, 1),
                (RubricCriterionId.REASONING, 1),
                (RubricCriterionId.COMMUNICATION, 2),
            ]
        ],
        feedback="Relevant explanation with some missing details.",
        strengths=["Explained the role of an interrupt service routine."],
        weaknesses=["Did not discuss interrupt latency in sufficient detail."],
        missing_topics=["interrupt priority"],
        suggested_improvement="Explain priority handling and latency trade-offs.",
    )


def test_question_resolver_uses_parent_rubric_for_follow_up():
    resolved = _question_for_exchange(
        _blueprint(),
        {
            "question_id": "TECHNICAL-01:followup:2",
            "parent_question_id": "TECHNICAL-01",
            "question": "How would you measure interrupt latency?",
            "difficulty": "MEDIUM",
            "expected_topics": ["latency measurement"],
        },
    )

    assert resolved["question"] == "How would you measure interrupt latency?"
    assert resolved["expected_topics"] == ["latency measurement"]
    assert len(resolved["evaluation_points"]) == 4


def test_question_resolver_fails_early_for_missing_parent_question():
    with pytest.raises(ValueError, match="Could not resolve evaluation rubric"):
        _question_for_exchange(
            _blueprint(),
            {"question_id": "MISSING-01", "question": "A follow-up"},
        )


def test_async_evaluation_scrubs_unverified_quote_without_failing(monkeypatch):
    invalid_evaluation = _evaluation("The candidate explained advanced interrupt scheduling.")
    monkeypatch.setattr(
        answer_evaluation_service,
        "generate_structured_output",
        lambda **_kwargs: invalid_evaluation,
    )
    question = {
        "question": "Explain interrupts.",
        "difficulty": "MEDIUM",
        "expected_topics": ["ISR", "latency"],
        "evaluation_points": [
            {
                "criterion_id": item.value,
                "criterion": item.value.title(),
                "description": f"Assess {item.value.lower()}.",
                "max_score": maximum,
            }
            for item, maximum in [
                (RubricCriterionId.ACCURACY, 4),
                (RubricCriterionId.COVERAGE, 2),
                (RubricCriterionId.REASONING, 2),
                (RubricCriterionId.COMMUNICATION, 2),
            ]
        ],
    }

    result = evaluate_answer(
        question=question,
        candidate_answer="An interrupt invokes an ISR and adds handling latency.",
        allow_unverified_evidence=True,
    )

    coverage = next(item for item in result.criteria if item.criterion_id == "COVERAGE")
    assert coverage.awarded_score == 1
    assert coverage.evidence_verified is False
    assert coverage.evidence == "Evidence excerpt could not be verified against the answer."


def test_strict_evaluation_still_rejects_unverified_quote(monkeypatch):
    invalid_evaluation = _evaluation("A fabricated technical sentence.")
    monkeypatch.setattr(
        answer_evaluation_service,
        "generate_structured_output",
        lambda **_kwargs: invalid_evaluation,
    )
    question = {
        "question": "Explain interrupts.",
        "difficulty": "MEDIUM",
        "expected_topics": ["ISR", "latency"],
        "evaluation_points": [
            {
                "criterion_id": item.value,
                "criterion": item.value.title(),
                "description": f"Assess {item.value.lower()}.",
                "max_score": maximum,
            }
            for item, maximum in [
                (RubricCriterionId.ACCURACY, 4),
                (RubricCriterionId.COVERAGE, 2),
                (RubricCriterionId.REASONING, 2),
                (RubricCriterionId.COMMUNICATION, 2),
            ]
        ],
    }

    from app.ai.providers.errors import LLMInvalidResponseError
    with pytest.raises(LLMInvalidResponseError):
        evaluate_answer(
            question=question,
            candidate_answer="An interrupt invokes an ISR.",
        )


def test_report_schema_rejects_empty_strength_and_improvement_sections():
    with pytest.raises(ValueError):
        InterviewReportNarrativeSchema(
            strengths=[],
            areas_for_improvement=[],
            summary="A sufficiently long summary that should still be rejected when both lists are empty.",
        )


def test_report_schema_accepts_complete_report():
    report = InterviewReportNarrativeSchema(
        strengths=["Explained the main design choices accurately."],
        areas_for_improvement=["Discuss timing constraints and edge cases in more detail."],
        summary=(
            "The candidate explained the core design concepts and their practical use. "
            "Several implementation trade-offs were identified, while timing analysis "
            "and failure handling need more detailed discussion."
        ),
    )

    assert report.strengths
    assert report.areas_for_improvement


def test_answer_and_final_report_jobs_are_enqueued_atomically(monkeypatch):
    import uuid

    from app.models.conversation_turn import ConversationTurn
    from app.models.evaluation_job import EvaluationJob
    from app.models.interview_event import InterviewEvent
    from app.models.report import Report
    from app.repositories.interview_runtime_repository import InterviewRuntimeRepository
    from app.schemas.report import ReportCreate

    class _Query:
        def __init__(self, update_count):
            self.update_count = update_count

        def filter(self, *_conditions):
            return self

        def update(self, *_args, **_kwargs):
            return self.update_count

    class _Db:
        def __init__(self, update_count=1):
            self.update_count = update_count
            self.added = []
            self.committed = False
            self.rolled_back = False

        def query(self, _model):
            return _Query(self.update_count)

        def add(self, item):
            self.added.append(item)

        def flush(self):
            for item in self.added:
                if isinstance(item, ConversationTurn) and item.id is None:
                    item.id = uuid.uuid4()

        def commit(self):
            self.committed = True

        def rollback(self):
            self.rolled_back = True
            self.added.clear()

    session_id = uuid.uuid4()
    report = ReportCreate(
        interview_session_id=session_id,
        overall_score=None,
        report_json={"report_status": "PENDING"},
        pdf_storage_path=None,
    )
    db = _Db()
    persisted = InterviewRuntimeRepository().persist_answer_transition(
        db,
        interview_session_id=session_id,
        expected_version=4,
        next_state={"version": 5},
        turn_number=1,
        exchange_json={"candidate_answer": "Answer"},
        completed=True,
        report=report,
    )

    assert persisted is True
    assert db.committed is True
    turns = [item for item in db.added if isinstance(item, ConversationTurn)]
    jobs = [item for item in db.added if isinstance(item, EvaluationJob)]
    reports = [item for item in db.added if isinstance(item, Report)]
    assert len(turns) == 1
    assert len(jobs) == 2
    assert len(reports) == 1
    assert [item.kind for item in db.added if isinstance(item, InterviewEvent)] == ['interview.completed']
    assert {item.job_type for item in jobs} == {"ANSWER_EVALUATION", "FINAL_REPORT"}
    answer_job = next(item for item in jobs if item.job_type == "ANSWER_EVALUATION")
    assert answer_job.conversation_turn_id == turns[0].id
    assert answer_job.idempotency_key == f"answer:{turns[0].id}"


def test_stale_runtime_version_rejects_answer_without_enqueueing_jobs():
    import uuid

    from app.repositories.interview_runtime_repository import InterviewRuntimeRepository

    class _Query:
        def filter(self, *_conditions):
            return self

        def update(self, *_args, **_kwargs):
            return 0

    class _Db:
        def __init__(self):
            self.added = []
            self.rolled_back = False

        def query(self, _model):
            return _Query()

        def add(self, item):
            self.added.append(item)

        def rollback(self):
            self.rolled_back = True

    db = _Db()
    persisted = InterviewRuntimeRepository().persist_answer_transition(
        db,
        interview_session_id=uuid.uuid4(),
        expected_version=1,
        next_state={"version": 2},
        turn_number=1,
        exchange_json={"candidate_answer": "Answer"},
        completed=False,
    )

    assert persisted is False
    assert db.rolled_back is True
    assert db.added == []


def test_output_truncation_fails_job_immediately_without_repeating_same_request():
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from uuid import uuid4

    from app.ai.providers.errors import LLMOutputTruncatedError
    from app.repositories.evaluation_job_repository import ClaimedEvaluationJob, EvaluationJobRepository, FAILED

    now = datetime.now(timezone.utc)
    job = SimpleNamespace(
        id=uuid4(),
        attempts=1,
        max_attempts=3,
        locked_at=now,
        last_error=None,
        status="PROCESSING",
        completed_at=None,
        available_at=now,
    )

    class FakeSession:
        committed = False

        def scalar(self, _statement):
            return job

        def commit(self):
            self.committed = True

    db = FakeSession()
    EvaluationJobRepository().retry_or_fail(
        db,
        ClaimedEvaluationJob(job.id, uuid4(), None, 'ANSWER_EVALUATION', job.attempts, job.max_attempts),
        LLMOutputTruncatedError("max_tokens reached at 4096"),
        lambda *_: None,
    )

    assert job.status == FAILED
    assert job.attempts == 1
    assert job.completed_at is not None
    assert job.locked_at is None
    assert "LLMOutputTruncatedError" in job.last_error
    assert db.committed is True


def test_transient_provider_timeout_is_still_retried_with_backoff():
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from uuid import uuid4

    from app.ai.providers.errors import LLMTimeoutError
    from app.repositories.evaluation_job_repository import ClaimedEvaluationJob, EvaluationJobRepository, PENDING

    now = datetime.now(timezone.utc)
    job = SimpleNamespace(
        id=uuid4(),
        attempts=1,
        max_attempts=3,
        locked_at=now,
        last_error=None,
        status="PROCESSING",
        completed_at=None,
        available_at=now,
    )

    class FakeSession:
        committed = False

        def scalar(self, _statement):
            return job

        def commit(self):
            self.committed = True

    db = FakeSession()
    EvaluationJobRepository().retry_or_fail(
        db,
        ClaimedEvaluationJob(job.id, uuid4(), None, 'ANSWER_EVALUATION', job.attempts, job.max_attempts),
        LLMTimeoutError("temporary timeout"),
        lambda *_: None,
    )

    assert job.status == PENDING
    assert job.completed_at is None
    assert job.available_at > now
    assert job.locked_at is None
    assert db.committed is True
