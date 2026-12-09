from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.ai.schemas import AnswerEvaluationSchema, CriterionEvaluationSchema, InterviewReportNarrativeSchema
from app.core.interview_design import RubricCriterionId
from app.services.answer_evaluation_service import evaluate_answer
from app.services import answer_evaluation_service
from app.workers.evaluation_worker import (
    _question_for_exchange,
    build_fallback_narrative,
)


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


def test_fallback_narrative_always_populates_strengths_improvements_and_summary():
    narrative = build_fallback_narrative(
        [
            {
                "exchange": {"question_type": "MAIN"},
                "evaluation": {
                    "strengths": ["Explained ISR execution."],
                    "weaknesses": ["Did not discuss interrupt priorities."],
                    "missing_topics": ["interrupt priorities"],
                    "suggested_improvement": "Explain priority inversion and latency.",
                    "criteria": [
                        {
                            "criterion_id": "ACCURACY",
                            "awarded_score": 4,
                            "maximum_score": 4,
                        }
                    ],
                },
            },
            {"exchange": {"question_type": "FOLLOW_UP"}, "evaluation": None},
        ]
    )

    assert narrative["strengths"]
    assert narrative["areas_for_improvement"]
    assert len(narrative["summary"]) >= 60
    assert "2 answered turns" in narrative["summary"]


def test_fallback_narrative_is_explicit_when_no_answer_evaluations_exist():
    narrative = build_fallback_narrative(
        [{"exchange": {"question_type": "MAIN"}, "evaluation": None}]
    )

    assert narrative["strengths"]
    assert narrative["areas_for_improvement"]
    assert "did not establish" in narrative["strengths"][0]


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


class _FakeQuery:
    def __init__(self, items):
        self.items = items

    def filter(self, *_conditions):
        return self

    def order_by(self, *_columns):
        return self

    def first(self):
        return self.items[0] if self.items else None

    def all(self):
        return list(self.items)


class _FakeWorkerSession:
    def __init__(self, *, report, blueprint, turns, answer_jobs, report_job):
        from app.models.conversation_turn import ConversationTurn
        from app.models.evaluation_job import EvaluationJob
        from app.models.interview_blueprint import InterviewBlueprint
        from app.models.report import Report

        self._items = {
            Report: [report],
            InterviewBlueprint: [blueprint],
            ConversationTurn: turns,
            EvaluationJob: answer_jobs,
        }
        self._report_job = report_job
        self.closed = False
        self.committed = False

    def query(self, model):
        return _FakeQuery(self._items.get(model, []))

    def get(self, model, _key):
        from app.models.evaluation_job import EvaluationJob

        return self._report_job if model is EvaluationJob else None

    def commit(self):
        self.committed = True

    def rollback(self):
        raise AssertionError("Unexpected rollback in worker test")

    def close(self):
        self.closed = True


def test_report_worker_populates_strengths_and_improvements(monkeypatch):
    from app.models.evaluation_job import EvaluationJob
    from app.workers.evaluation_worker import EvaluationWorker

    session_id = __import__("uuid").uuid4()
    job_id = __import__("uuid").uuid4()
    report = SimpleNamespace(
        interview_session_id=session_id,
        report_json={"report_status": "PENDING"},
        overall_score=None,
    )
    blueprint = SimpleNamespace(blueprint_json={"sections": []})
    turn = SimpleNamespace(
        exchange_json={
            "question_type": "MAIN",
            "question": "Explain interrupts.",
            "candidate_answer": "An interrupt invokes an ISR.",
        },
        evaluation_json=None,
    )
    answer_job = SimpleNamespace(status="FAILED")
    report_job = SimpleNamespace(status="PROCESSING")
    read_session = _FakeWorkerSession(
        report=report, blueprint=blueprint, turns=[turn],
        answer_jobs=[answer_job], report_job=report_job,
    )
    write_session = _FakeWorkerSession(
        report=report, blueprint=blueprint, turns=[turn],
        answer_jobs=[answer_job], report_job=report_job,
    )
    sessions = iter([read_session, write_session])

    from app.ai.schemas import InterviewReportNarrativeSchema

    worker = EvaluationWorker(
        session_factory=lambda: next(sessions),
        report_generator=lambda **_kwargs: InterviewReportNarrativeSchema(
            strengths=["Explained the ISR role accurately."],
            areas_for_improvement=["Discuss interrupt priorities and latency."],
            summary=(
                "The candidate explained the interrupt service routine at a basic level. "
                "Further discussion should cover priorities and latency constraints."
            ),
        ),
    )
    worker._process_report(job_id, session_id)

    assert report.report_json["strengths"] == ["Explained the ISR role accurately."]
    assert report.report_json["areas_for_improvement"] == [
        "Discuss interrupt priorities and latency."
    ]
    assert report.report_json["report_status"] == "PARTIAL"
    assert report.report_json["evaluation_status"] == "PARTIAL"
    assert report.report_json["narrative_source"] == "MODEL"
    assert "Automated scoring could not be completed for 1 of 1 answers" in report.report_json["summary"]
    assert report_job.status == "COMPLETED"
    assert write_session.committed is True


def test_report_worker_uses_nonempty_deterministic_fallback_when_model_fails():
    from app.workers.evaluation_worker import EvaluationWorker

    session_id = __import__("uuid").uuid4()
    job_id = __import__("uuid").uuid4()
    report = SimpleNamespace(
        interview_session_id=session_id,
        report_json={"report_status": "PENDING"},
        overall_score=None,
    )
    blueprint = SimpleNamespace(blueprint_json={"sections": []})
    turn = SimpleNamespace(
        exchange_json={
            "question_type": "MAIN",
            "question": "Explain interrupts.",
            "candidate_answer": "An interrupt invokes an ISR.",
        },
        evaluation_json=None,
    )
    answer_job = SimpleNamespace(status="FAILED")
    report_job = SimpleNamespace(status="PROCESSING")
    read_session = _FakeWorkerSession(
        report=report, blueprint=blueprint, turns=[turn],
        answer_jobs=[answer_job], report_job=report_job,
    )
    write_session = _FakeWorkerSession(
        report=report, blueprint=blueprint, turns=[turn],
        answer_jobs=[answer_job], report_job=report_job,
    )
    sessions = iter([read_session, write_session])

    worker = EvaluationWorker(
        session_factory=lambda: next(sessions),
        report_generator=lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("provider down")),
    )
    worker._process_report(job_id, session_id)

    assert report.report_json["strengths"]
    assert report.report_json["areas_for_improvement"]
    assert len(report.report_json["summary"]) >= 60
    assert report.report_json["narrative_source"] == "DETERMINISTIC_FALLBACK"
    assert report_job.status == "COMPLETED"


def test_answer_and_final_report_jobs_are_enqueued_atomically(monkeypatch):
    import uuid

    from app.models.conversation_turn import ConversationTurn
    from app.models.evaluation_job import EvaluationJob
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


def test_terminal_report_job_failure_still_populates_qualitative_sections():
    from app.models.conversation_turn import ConversationTurn
    from app.models.evaluation_job import EvaluationJob
    from app.models.interview_blueprint import InterviewBlueprint
    from app.models.report import Report
    from app.workers.evaluation_worker import EvaluationWorker

    session_id = __import__("uuid").uuid4()
    job_id = __import__("uuid").uuid4()
    report = SimpleNamespace(
        interview_session_id=session_id,
        report_json={"report_status": "PENDING"},
        overall_score=None,
    )
    turn = SimpleNamespace(
        exchange_json={
            "question_type": "MAIN",
            "question": "Explain interrupt handling.",
            "candidate_answer": "An interrupt invokes an ISR.",
        },
        evaluation_json=None,
    )
    failed_job = SimpleNamespace(status="FAILED")

    class _FailureDb(_FakeWorkerSession):
        def query(self, model):
            if model is Report:
                return _FakeQuery([report])
            if model is ConversationTurn:
                return _FakeQuery([turn])
            return _FakeQuery([])

        def get(self, model, _key):
            return failed_job if model is EvaluationJob else None

    db = _FailureDb(
        report=report,
        blueprint=SimpleNamespace(blueprint_json={"sections": []}),
        turns=[turn],
        answer_jobs=[],
        report_job=failed_job,
    )

    EvaluationWorker._mark_report_failure_if_terminal(db, session_id, job_id)

    assert report.report_json["report_status"] == "FAILED"
    assert report.report_json["strengths"]
    assert report.report_json["areas_for_improvement"]
    assert report.report_json["narrative_source"] == "DETERMINISTIC_FALLBACK"
    assert len(report.report_json["summary"]) >= 60
    assert db.committed is True


def test_output_truncation_fails_job_immediately_without_repeating_same_request():
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from uuid import uuid4

    from app.ai.providers.errors import LLMOutputTruncatedError
    from app.repositories.evaluation_job_repository import EvaluationJobRepository, FAILED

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

        def get(self, _model, _job_id):
            return job

        def commit(self):
            self.committed = True

    db = FakeSession()
    EvaluationJobRepository().retry_or_fail(
        db,
        job.id,
        LLMOutputTruncatedError("max_tokens reached at 4096"),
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
    from app.repositories.evaluation_job_repository import EvaluationJobRepository, PENDING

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

        def get(self, _model, _job_id):
            return job

        def commit(self):
            self.committed = True

    db = FakeSession()
    EvaluationJobRepository().retry_or_fail(
        db,
        job.id,
        LLMTimeoutError("temporary timeout"),
    )

    assert job.status == PENDING
    assert job.completed_at is None
    assert job.available_at > now
    assert job.locked_at is None
    assert db.committed is True
