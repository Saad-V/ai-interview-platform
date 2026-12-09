import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

from fastapi import HTTPException
from app.ai.providers.errors import LLMUnavailableError
import pytest

from app.api.v1 import interview_sessions
from app.core.enums import InterviewDifficulty, InterviewStatus
from app.core.interview_design import RUBRIC_VERSION
from app.schemas.interview_blueprint import InterviewBlueprintCreate
from app.schemas.interview_history import InterviewSessionHistoryPage
from app.schemas.interview_runtime_schema import (
    SubmitAnswerRequest,
    SubmitAnswerResponse,
)
from app.services import interview_service


def test_submit_answer_endpoint_uses_service_handler(monkeypatch):
    session_id = uuid.uuid4()
    request = SubmitAnswerRequest(answer="sample answer")
    captured = {}

    def fake_submit_answer_service(db, interview_session_id, answer):
        captured["db"] = db
        captured["session_id"] = interview_session_id
        captured["answer"] = answer
        return {"ok": True}

    monkeypatch.setattr(
        interview_sessions,
        "submit_answer_service",
        fake_submit_answer_service,
    )

    object_instance = object()
    result = interview_sessions.submit_answer(
        session_id,
        request,
        object_instance,
        SimpleNamespace(id=session_id, user_id=uuid.uuid4(), organization_id=None),
    )

    assert result == {"ok": True}
    assert captured["session_id"] == session_id
    assert captured["answer"] == "sample answer"
    assert captured["db"] is object_instance


def test_submit_answer_returns_contextual_follow_up_without_scoring(monkeypatch):
    from app.ai.schemas import LiveInterviewDecisionSchema
    from app.services.interview_runtime.question_selector import flatten_question_bank
    from app.services.interview_runtime.state import create_initial_runtime_state

    session_id = uuid.uuid4()
    blueprint_json = {
        "sections": [
            {
                "category": "INTRODUCTION",
                "title": "Introduction",
                "questions": [
                    {
                        "question": "Explain a technical project you have built.",
                        "expected_topics": ["project architecture"],
                        "difficulty": "MEDIUM",
                    },
                    {
                        "question": "How did you test the reliability of that project?",
                        "expected_topics": ["testing", "reliability"],
                        "difficulty": "MEDIUM",
                    },
                ],
            }
        ]
    }
    question_bank = flatten_question_bank(blueprint_json)
    state = create_initial_runtime_state(question_bank)
    interview = SimpleNamespace(
        status=InterviewStatus.IN_PROGRESS,
        runtime_state_json=state,
        runtime_version=0,
        planned_duration_minutes=30,
        difficulty=InterviewDifficulty.MEDIUM,
    )
    saved = {}

    monkeypatch.setattr(interview_service.interview_repository, "get_by_id", lambda **_kwargs: interview)
    monkeypatch.setattr(
        interview_service.interview_blueprint_repository,
        "get_by_session_id",
        lambda **_kwargs: SimpleNamespace(blueprint_json=blueprint_json),
    )
    monkeypatch.setattr(interview_service.conversation_turn_repository, "get_by_session_id", lambda **_kwargs: [])
    monkeypatch.setattr(
        interview_service,
        "decide_next_action",
        lambda _context: LiveInterviewDecisionSchema(
            action="PROBE",
            reason="The candidate named a project but did not explain the design trade-off.",
            follow_up_question="What trade-off influenced your choice of architecture?",
            interviewer_message="Let's explore one design decision from that project.",
            missing_topics=["architecture trade-offs"],
        ),
    )
    monkeypatch.setattr(
        interview_service.runtime_repository,
        "persist_answer_transition",
        lambda **kwargs: saved.update(kwargs) or True,
    )

    result = interview_service.submit_answer(
        db=object(),
        interview_session_id=session_id,
        answer="I built a project using FastAPI and PostgreSQL.",
    )

    assert result["interview_completed"] is False
    assert result["action"] == "PROBE"
    assert result["current_question"].question_type == "FOLLOW_UP"
    assert result["current_question"].question == "What trade-off influenced your choice of architecture?"
    assert saved["exchange_json"]["candidate_answer"].startswith("I built a project")
    assert "evaluation_json" not in saved
    assert saved["next_state"]["probe_count"] == 1


def test_start_interview_sets_model_used_for_blueprint(monkeypatch):
    session_id = uuid.uuid4()

    monkeypatch.setattr(
        interview_service.interview_repository,
        "get_by_id",
        lambda db, interview_session_id: SimpleNamespace(
            planned_duration_minutes=30,
            difficulty=InterviewDifficulty.MEDIUM,
            status=InterviewStatus.CREATED,
        ),
    )
    monkeypatch.setattr(
        interview_service.candidate_profile_repository,
        "get_by_session_id",
        lambda db, interview_session_id: None,
    )
    monkeypatch.setattr(
        interview_service.job_profile_repository,
        "get_by_session_id",
        lambda db, interview_session_id: None,
    )
    monkeypatch.setattr(
        interview_service.interview_blueprint_repository,
        "get_by_session_id",
        lambda db, interview_session_id: None,
    )
    monkeypatch.setattr(
        interview_service.resume_repository,
        "get_by_session_id",
        lambda db, interview_session_id: SimpleNamespace(storage_path="resume.pdf"),
    )
    monkeypatch.setattr(
        interview_service.job_description_repository,
        "get_by_session_id",
        lambda db, interview_session_id: SimpleNamespace(storage_path="job_description.pdf"),
    )
    monkeypatch.setattr(interview_service, "extract_text", lambda _path: "sample text")
    monkeypatch.setattr(
        interview_service.interview_repository,
        "claim_for_preparation",
        lambda *_args: True,
    )
    monkeypatch.setattr(
        interview_service,
        "generate_candidate_profile",
        lambda text: SimpleNamespace(model_dump=lambda: {"candidate": "profile"}),
    )
    monkeypatch.setattr(
        interview_service,
        "generate_job_profile",
        lambda text: SimpleNamespace(model_dump=lambda: {"job": "profile"}),
    )
    monkeypatch.setattr(
        interview_service,
        "generate_interview_blueprint",
        lambda **kwargs: SimpleNamespace(model_dump=lambda: {"sections": []}),
    )

    captured = {}

    monkeypatch.setattr(
        interview_service.candidate_profile_repository,
        "create_or_update",
        lambda db, candidate_profile: object(),
    )
    monkeypatch.setattr(
        interview_service.job_profile_repository,
        "create_or_update",
        lambda db, job_profile: object(),
    )

    def fake_blueprint_create(db, blueprint):
        captured["blueprint"] = blueprint
        return object()

    monkeypatch.setattr(
        interview_service.interview_blueprint_repository,
        "create_or_update",
        fake_blueprint_create,
    )
    monkeypatch.setattr(
        interview_service.interview_repository,
        "update_status",
        lambda db, interview_session_id, new_status: None,
    )

    result = interview_service.start_interview(db=object(), interview_session_id=session_id)

    assert result == {"Message": "Interview Session Started Successfully"}
    assert isinstance(captured["blueprint"], InterviewBlueprintCreate)
    assert captured["blueprint"].model_used == (interview_service.settings.sarvam_preparation_model or interview_service.settings.sarvam_model)


def test_start_interview_generates_candidate_and_job_profiles_concurrently(monkeypatch):
    import threading

    session_id = uuid.uuid4()
    barrier = threading.Barrier(2, timeout=2)
    calls = []

    monkeypatch.setattr(
        interview_service.interview_repository,
        "get_by_id",
        lambda *_args, **_kwargs: SimpleNamespace(
            planned_duration_minutes=30,
            difficulty=InterviewDifficulty.MEDIUM,
            status=InterviewStatus.CREATED,
        ),
    )
    monkeypatch.setattr(
        interview_service.resume_repository,
        "get_by_session_id",
        lambda *_args: SimpleNamespace(storage_path="resume.pdf"),
    )
    monkeypatch.setattr(
        interview_service.job_description_repository,
        "get_by_session_id",
        lambda *_args: SimpleNamespace(storage_path="job.pdf"),
    )
    monkeypatch.setattr(interview_service, "extract_text", lambda _path: "non-empty text")
    monkeypatch.setattr(
        interview_service.interview_repository,
        "claim_for_preparation",
        lambda *_args: True,
    )

    def candidate_profile(_text):
        calls.append("candidate")
        barrier.wait()
        return SimpleNamespace(model_dump=lambda: {"candidate": True})

    def job_profile(_text):
        calls.append("job")
        barrier.wait()
        return SimpleNamespace(model_dump=lambda: {"job": True})

    monkeypatch.setattr(interview_service, "generate_candidate_profile", candidate_profile)
    monkeypatch.setattr(interview_service, "generate_job_profile", job_profile)
    monkeypatch.setattr(
        interview_service,
        "generate_interview_blueprint",
        lambda **_kwargs: SimpleNamespace(model_dump=lambda: {"sections": []}),
    )
    monkeypatch.setattr(
        interview_service.candidate_profile_repository,
        "create_or_update",
        lambda **_kwargs: None,
    )
    monkeypatch.setattr(
        interview_service.job_profile_repository,
        "create_or_update",
        lambda **_kwargs: None,
    )
    monkeypatch.setattr(
        interview_service.interview_blueprint_repository,
        "create_or_update",
        lambda **_kwargs: None,
    )
    monkeypatch.setattr(
        interview_service.interview_repository,
        "update_status",
        lambda **_kwargs: None,
    )

    result = interview_service.start_interview(object(), session_id)

    assert result["Message"] == "Interview Session Started Successfully"
    assert sorted(calls) == ["candidate", "job"]


def test_start_interview_fails_before_marking_parsing_when_resume_missing(monkeypatch):
    session_id = uuid.uuid4()
    status_updates = []
    monkeypatch.setattr(
        interview_service.interview_repository,
        "get_by_id",
        lambda *_args, **_kwargs: SimpleNamespace(status=InterviewStatus.CREATED),
    )
    monkeypatch.setattr(
        interview_service.resume_repository,
        "get_by_session_id",
        lambda *_args: None,
    )
    monkeypatch.setattr(
        interview_service.interview_repository,
        "update_status",
        lambda **kwargs: status_updates.append(kwargs),
    )

    with pytest.raises(HTTPException) as exc_info:
        interview_service.start_interview(object(), session_id)

    assert exc_info.value.status_code == 404
    assert status_updates == []


def test_start_interview_rejects_a_duplicate_preparation_claim(monkeypatch):
    session_id = uuid.uuid4()
    generated = []

    monkeypatch.setattr(
        interview_service.interview_repository,
        "get_by_id",
        lambda *_args, **_kwargs: SimpleNamespace(status=InterviewStatus.CREATED),
    )
    monkeypatch.setattr(
        interview_service.resume_repository,
        "get_by_session_id",
        lambda *_args: SimpleNamespace(storage_path="resume.pdf"),
    )
    monkeypatch.setattr(
        interview_service.job_description_repository,
        "get_by_session_id",
        lambda *_args: SimpleNamespace(storage_path="job.pdf"),
    )
    monkeypatch.setattr(
        interview_service.interview_repository,
        "claim_for_preparation",
        lambda *_args: False,
    )
    monkeypatch.setattr(
        interview_service,
        "generate_candidate_profile",
        lambda *_args: generated.append("candidate"),
    )

    with pytest.raises(HTTPException) as exc_info:
        interview_service.start_interview(object(), session_id)

    assert exc_info.value.status_code == 409
    assert generated == []

def test_start_interview_returns_503_when_ai_service_is_unavailable(monkeypatch):
    session_id = uuid.uuid4()

    monkeypatch.setattr(
        interview_service.interview_repository,
        "get_by_id",
        lambda db, interview_session_id: SimpleNamespace(
            planned_duration_minutes=30,
            difficulty=InterviewDifficulty.MEDIUM,
            status=InterviewStatus.CREATED,
        ),
    )
    monkeypatch.setattr(
        interview_service.resume_repository,
        "get_by_session_id",
        lambda db, interview_session_id: SimpleNamespace(storage_path="resume.pdf"),
    )
    monkeypatch.setattr(
        interview_service.job_description_repository,
        "get_by_session_id",
        lambda db, interview_session_id: SimpleNamespace(storage_path="job_description.pdf"),
    )
    monkeypatch.setattr(interview_service, "extract_text", lambda _path: "sample text")
    monkeypatch.setattr(
        interview_service.interview_repository,
        "claim_for_preparation",
        lambda *_args: True,
    )
    monkeypatch.setattr(
        interview_service,
        "generate_candidate_profile",
        lambda text: (_ for _ in ()).throw(
            LLMUnavailableError("provider unavailable")
        ),
    )
    monkeypatch.setattr(
        interview_service,
        "generate_job_profile",
        lambda text: SimpleNamespace(model_dump=lambda: {"job": "profile"}),
    )
    monkeypatch.setattr(interview_service.interview_repository, "update_status", lambda **kwargs: None)

    try:
        interview_service.start_interview(db=object(), interview_session_id=session_id)
        assert False, "Expected HTTPException"
    except HTTPException as exc:
        assert exc.status_code == 503
        assert "temporarily unavailable" in exc.detail.lower()


def test_history_page_scopes_user_and_normalizes_report_fields(monkeypatch):
    user_id = uuid.uuid4()
    session_id = uuid.uuid4()
    session = SimpleNamespace(
        id=session_id,
        status=InterviewStatus.COMPLETED,
        difficulty=InterviewDifficulty.MEDIUM,
        planned_duration_minutes=30,
        created_at=datetime.now(timezone.utc),
        completed_at=datetime.now(timezone.utc),
    )
    report = SimpleNamespace(
        overall_score=84,
        report_json={
            "overall_percentage": 84,
            "technical_percentage": 82,
            "communication_percentage": 86,
            "strengths": ["Clear reasoning"],
            "areas_for_improvement": ["Add more detail"],
            "summary": "A strong interview.",
            "recommendation": "Hire",
        }
    )
    captured = {}

    def get_page(db, user_id, limit, cursor):
        captured.update(user_id=user_id, limit=limit, cursor=cursor)
        return [(session, report, 4), (SimpleNamespace(), None, 0)]

    monkeypatch.setattr(
        interview_service.interview_repository,
        "get_history_page_for_user",
        get_page,
    )

    result = interview_service.get_interview_history_page(
        db=object(),
        user_id=user_id,
        limit=1,
        cursor=None,
    )

    assert captured == {"user_id": user_id, "limit": 1, "cursor": None}
    assert isinstance(result, InterviewSessionHistoryPage)
    assert result.items[0].turn_count == 4
    assert result.items[0].report_preview is not None
    assert result.items[0].report_preview.overall_score == 84
    assert result.items[0].report_preview.summary == "A strong interview."
    assert result.items[0].report_preview.recommendation == "Hire"
    assert result.next_cursor == session_id


def test_history_page_rejects_cursor_not_owned_by_user(monkeypatch):
    monkeypatch.setattr(
        interview_service.interview_repository,
        "get_history_page_for_user",
        lambda **_kwargs: None,
    )

    with pytest.raises(HTTPException) as exc_info:
        interview_service.get_interview_history_page(
            db=object(),
            user_id=uuid.uuid4(),
            limit=20,
            cursor=uuid.uuid4(),
        )

    assert exc_info.value.status_code == 400


def test_history_detail_does_not_disclose_other_users_sessions(monkeypatch):
    monkeypatch.setattr(
        interview_service.interview_repository,
        "get_by_id_for_user",
        lambda **_kwargs: None,
    )

    with pytest.raises(HTTPException) as exc_info:
        interview_service.get_interview_history_detail(
            db=object(),
            interview_session_id=uuid.uuid4(),
            user_id=uuid.uuid4(),
        )

    assert exc_info.value.status_code == 404


def test_history_detail_accepts_legacy_report_fields(monkeypatch):
    session_id = uuid.uuid4()
    session = SimpleNamespace(
        id=session_id,
        status=InterviewStatus.COMPLETED,
        difficulty=InterviewDifficulty.MEDIUM,
        planned_duration_minutes=30,
        created_at=datetime.now(timezone.utc),
        completed_at=datetime.now(timezone.utc),
    )
    report = SimpleNamespace(
        overall_score=76,
        report_json={
            "overall_percentage": 76,
            "strengths": ["Clear explanation"],
            "improvements": ["Add more detail"],
            "summary": "A capable interview.",
            "hiring_recommendation": "Consider",
        },
    )
    monkeypatch.setattr(
        interview_service.interview_repository,
        "get_by_id_for_user",
        lambda **_kwargs: session,
    )
    monkeypatch.setattr(
        interview_service.report_repository,
        "get_by_session_id",
        lambda *_args: report,
    )
    monkeypatch.setattr(
        interview_service.interview_repository,
        "count_turns",
        lambda *_args: 2,
    )

    result = interview_service.get_interview_history_detail(
        db=object(),
        interview_session_id=session_id,
        user_id=uuid.uuid4(),
    )

    assert result.report is not None
    assert result.report.overall_score == 76
    assert result.report.technical_score is None
    assert result.report.areas_for_improvement == ["Add more detail"]
    assert result.report.recommendation == "Consider"


def test_turn_history_returns_answer_evaluation(monkeypatch):
    user_id = uuid.uuid4()
    session_id = uuid.uuid4()
    turn = SimpleNamespace(
        id=uuid.uuid4(),
        interview_session_id=session_id,
        turn_number=1,
        created_at=datetime.now(timezone.utc),
        completed_at=None,
        exchange_json={
            "section_title": "Experience",
            "question": "What did you improve?",
            "candidate_answer": "I simplified the deployment process.",
        },
        evaluation_json={
            "awarded_score": 8,
            "maximum_score": 10,
            "technical_percentage": 80,
            "communication_percentage": 90,
            "feedback": "A focused example.",
            "strengths": ["Clear outcome"],
            "weaknesses": [],
            "missing_topics": [],
            "suggested_improvement": "Quantify the time saved.",
        },
    )
    monkeypatch.setattr(
        interview_service.interview_repository,
        "get_by_id_for_user",
        lambda **_kwargs: SimpleNamespace(id=session_id),
    )
    monkeypatch.setattr(
        interview_service.conversation_turn_repository,
        "get_by_session_id",
        lambda **_kwargs: [turn],
    )

    result = interview_service.get_interview_turn_history(
        db=object(),
        interview_session_id=session_id,
        user_id=user_id,
    )

    assert len(result) == 1
    assert result[0].candidate_answer == "I simplified the deployment process."
    assert result[0].evaluation is not None
    assert result[0].evaluation.awarded_score == 8


def test_turn_history_accepts_legacy_answer_and_evaluation_fields(monkeypatch):
    session_id = uuid.uuid4()
    turn = SimpleNamespace(
        id=uuid.uuid4(),
        interview_session_id=session_id,
        turn_number=1,
        created_at=datetime.now(timezone.utc),
        completed_at=None,
        exchange_json={"question": "What did you improve?", "answer": "I simplified deployment."},
        evaluation_json={
            "score": 4,
            "strengths": ["Clear outcome"],
            "weaknesses": ["Needs a metric"],
            "feedback": "A useful example.",
        },
    )
    monkeypatch.setattr(
        interview_service.interview_repository,
        "get_by_id_for_user",
        lambda **_kwargs: SimpleNamespace(id=session_id),
    )
    monkeypatch.setattr(
        interview_service.conversation_turn_repository,
        "get_by_session_id",
        lambda **_kwargs: [turn],
    )

    result = interview_service.get_interview_turn_history(
        db=object(),
        interview_session_id=session_id,
        user_id=uuid.uuid4(),
    )

    assert result[0].candidate_answer == "I simplified deployment."
    assert result[0].evaluation is not None
    assert result[0].evaluation.score == 4
    assert result[0].evaluation.awarded_score is None


def test_final_report_is_qualitative_and_does_not_score_each_answer(monkeypatch):
    from app.ai.schemas import LiveInterviewDecisionSchema
    from app.services.interview_runtime.question_selector import flatten_question_bank
    from app.services.interview_runtime.state import create_initial_runtime_state

    session_id = uuid.uuid4()
    blueprint_json = {
        "sections": [
            {
                "category": "TECHNICAL",
                "title": "Technical",
                "questions": [
                    {
                        "question": "Explain database integrity constraints.",
                        "expected_topics": ["foreign keys", "constraints"],
                        "difficulty": "MEDIUM",
                    }
                ],
            }
        ]
    }
    state = create_initial_runtime_state(flatten_question_bank(blueprint_json))
    interview = SimpleNamespace(
        status=InterviewStatus.IN_PROGRESS,
        runtime_state_json=state,
        runtime_version=0,
        planned_duration_minutes=30,
        difficulty=InterviewDifficulty.MEDIUM,
    )
    captured = {}
    monkeypatch.setattr(interview_service.interview_repository, "get_by_id", lambda **_kwargs: interview)
    monkeypatch.setattr(
        interview_service.interview_blueprint_repository,
        "get_by_session_id",
        lambda **_kwargs: SimpleNamespace(blueprint_json=blueprint_json),
    )
    monkeypatch.setattr(interview_service.conversation_turn_repository, "get_by_session_id", lambda **_kwargs: [])
    monkeypatch.setattr(
        interview_service,
        "decide_next_action",
        lambda _context: LiveInterviewDecisionSchema(
            action="ADVANCE",
            reason="The planned question has been answered.",
            covered_topics=["foreign keys", "constraints"],
            interviewer_message="Thanks. That completes the planned questions.",
        ),
    )
    monkeypatch.setattr(
        interview_service.runtime_repository,
        "persist_answer_transition",
        lambda **kwargs: captured.update(kwargs) or True,
    )

    result = interview_service.submit_answer(
        db=object(),
        interview_session_id=session_id,
        answer="Foreign keys enforce referential integrity between related tables.",
    )

    assert result["interview_completed"] is True
    assert result["report"]["overall_score"] is None
    assert result["report"]["recommendation"] == ""
    assert result["report"]["report_status"] == "PENDING"
    assert result["report"]["evaluation_status"] == "PENDING"
    assert result["report"]["strengths"] == []
    assert result["report"]["areas_for_improvement"] == []
    assert "being prepared" in result["report"]["summary"]
    assert captured["completed"] is True
    assert captured["report"].overall_score is None
    assert captured["report"].report_json["report_status"] == "PENDING"
    assert captured["exchange_json"]["candidate_answer"].startswith("Foreign keys")


def test_submit_answer_response_normalizes_final_report_scores():
    response = SubmitAnswerResponse.model_validate(
        {
            "interview_completed": True,
            "report": {
                "overall_percentage": 84,
                "technical_percentage": 82,
                "communication_percentage": 86,
                "strengths": ["Clear reasoning"],
                "areas_for_improvement": ["Add more detail"],
                "summary": "A strong interview.",
                "recommendation": "Hire",
            },
        }
    )

    assert response.report is not None
    assert response.report.model_dump() == {
        "overall_score": 84.0,
        "technical_score": 82.0,
        "communication_score": 86.0,
        "strengths": ["Clear reasoning"],
        "areas_for_improvement": ["Add more detail"],
        "summary": "A strong interview.",
        "recommendation": "Hire",
        "rubric_version": None,
        "total_awarded_score": None,
        "total_maximum_score": None,
        "question_count": None,
        "report_status": "COMPLETED",
        "evaluation_status": "PENDING",
        "evaluated_answer_count": None,
        "failed_answer_count": None,
        "unverified_evidence_count": None,
    }
