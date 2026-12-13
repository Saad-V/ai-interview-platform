import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.ai.schemas import InterviewReportNarrativeSchema, LiveInterviewDecisionSchema
from app.core.enums import InterviewDifficulty, InterviewStatus
from app.services import interview_service
from app.services.interview_runtime.controller import build_interview_controller_context
from app.services.interview_runtime.question_selector import (
    direct_question,
    flatten_question_bank,
    select_next_question,
)
from app.services.interview_runtime.state import (
    create_initial_runtime_state,
    question_response,
)


@pytest.mark.parametrize(("text", "expected"), [
    ("Thanks for explaining that. Let's explore another area. What changed?", "What changed?"),
    ("That makes sense! How did you test it?", "How did you test it?"),
    ("Got it. That makes sense.", ""),
    ("What makes you think that makes sense?", "What makes you think that makes sense?"),
    ("Great expectations aside, what happened?", "Great expectations aside, what happened?"),
    ("You mentioned Redis. Why Redis?", "You mentioned Redis. Why Redis?"),
])
def test_direct_question(text, expected):
    assert direct_question(text) == expected


@pytest.fixture
def blueprint():
    return {
        "sections": [
            {
                "category": "INTRODUCTION",
                "title": "Introduction",
                "questions": [
                    {
                        "question": "Tell me about a technical project you built.",
                        "expected_topics": ["project architecture", "your contribution"],
                        "difficulty": "MEDIUM",
                    }
                ],
            },
            {
                "category": "TECHNICAL",
                "title": "Technical Fundamentals",
                "questions": [
                    {
                        "question": "How would you debug an intermittent memory fault?",
                        "expected_topics": ["memory debugging", "reproduction", "instrumentation"],
                        "difficulty": "MEDIUM",
                    },
                    {
                        "question": "How would you validate a communication protocol implementation?",
                        "expected_topics": ["protocol testing", "edge cases"],
                        "difficulty": "MEDIUM",
                    },
                ],
            },
        ]
    }


def test_flatten_question_bank_assigns_stable_backend_ids(blueprint):
    bank = flatten_question_bank(blueprint)

    assert [item["question_id"] for item in bank] == [
        "INTRODUCTION-01",
        "TECHNICAL-01",
        "TECHNICAL-02",
    ]
    assert bank[1]["expected_topics"] == ["memory debugging", "reproduction", "instrumentation"]


def test_selector_prioritizes_questions_related_to_identified_gaps(blueprint):
    bank = flatten_question_bank(blueprint)

    selected = select_next_question(
        bank,
        asked_question_ids=["INTRODUCTION-01"],
        covered_topics=["project architecture"],
        missing_topics=["memory debugging", "reproduction"],
    )

    assert selected is not None
    assert selected["question_id"] == "TECHNICAL-01"


def test_selector_returns_none_when_question_bank_is_exhausted(blueprint):
    bank = flatten_question_bank(blueprint)

    assert select_next_question(
        bank,
        asked_question_ids=[item["question_id"] for item in bank],
        covered_topics=[],
        missing_topics=[],
    ) is None


def test_initial_state_and_question_response_have_consistent_progress(blueprint):
    bank = flatten_question_bank(blueprint)
    state = create_initial_runtime_state(bank)
    question = question_response(state, action="START")

    assert state["version"] == 0
    assert state["turn_number"] == 1
    assert question.question_type == "MAIN"
    assert question.main_question_number == 1
    assert question.main_questions_completed == 0
    assert question.total_main_questions == 3


def test_controller_context_is_bounded_and_includes_live_state():
    context = build_interview_controller_context(
        current_question={
            "question_id": "TECHNICAL-01",
            "question_type": "MAIN",
            "section_title": "Technical",
            "question": "Explain memory debugging.",
            "expected_topics": ["reproduction", "instrumentation"],
        },
        candidate_answer="A" * 9000,
        recent_turns=[{"question": f"Q{i}", "candidate_answer": f"A{i}"} for i in range(7)],
        remaining_questions=[{"question_id": f"Q{i}", "section_title": "Tech", "expected_topics": []} for i in range(20)],
        covered_topics=["C"],
        missing_topics=["M"],
        remaining_seconds=300,
        probe_count=1,
        clarification_count=0,
        consecutive_followups=1,
    )

    assert len(context["candidate_answer"]) == 8000
    assert len(context["recent_conversation"]) == 4
    assert len(context["remaining_questions"]) == 12
    assert context["limits"]["probe_count"] == 1


def test_begin_interview_persists_runtime_and_is_idempotent(monkeypatch, blueprint):
    session_id = uuid.uuid4()
    session = SimpleNamespace(status=InterviewStatus.READY, runtime_state_json=None, planned_duration_minutes=30)
    captured = {}
    monkeypatch.setattr(interview_service.interview_repository, "get_by_id", lambda **_kwargs: session)
    monkeypatch.setattr(
        interview_service.interview_blueprint_repository,
        "get_by_session_id",
        lambda **_kwargs: SimpleNamespace(blueprint_json=blueprint),
    )

    def start_runtime(**kwargs):
        captured.update(kwargs)
        return True

    monkeypatch.setattr(interview_service.runtime_repository, "start_runtime", start_runtime)

    result = interview_service.begin_interview(object(), session_id)

    assert result.question_type == "MAIN"
    assert result.question == "Tell me about a technical project you built."
    assert captured["runtime_state"]["version"] == 0
    assert captured["runtime_state"]["current_question"]["question_id"] == "INTRODUCTION-01"


def _setup_submit(monkeypatch, blueprint, decision):
    session_id = uuid.uuid4()
    bank = flatten_question_bank(blueprint)
    state = create_initial_runtime_state(bank)
    # Mark the introduction question complete and make the first technical
    # question active to isolate controller transition behavior.
    state["completed_main_question_ids"] = ["INTRODUCTION-01"]
    state["asked_question_ids"] = ["INTRODUCTION-01", "TECHNICAL-01"]
    active = bank[1]
    state["current_question"] = {
        **active,
        "question_type": "MAIN",
        "main_question_number": 2,
        "parent_question_id": None,
    }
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
        lambda **_kwargs: SimpleNamespace(blueprint_json=blueprint),
    )
    monkeypatch.setattr(interview_service.conversation_turn_repository, "get_by_session_id", lambda **_kwargs: [])
    monkeypatch.setattr(interview_service, "decide_next_action", lambda _context: decision)
    monkeypatch.setattr(
        interview_service.runtime_repository,
        "persist_answer_transition",
        lambda **kwargs: saved.update(kwargs) or True,
    )
    return session_id, interview, saved


def test_advance_uses_deterministic_selector_and_skips_model_question_selection(monkeypatch, blueprint):
    decision = LiveInterviewDecisionSchema(
        action="ADVANCE",
        reason="The answer addressed the memory fault question.",
        covered_topics=["memory debugging"],
        missing_topics=["protocol testing"],
        interviewer_message="Let's move to protocol validation.",
    )
    session_id, _interview, saved = _setup_submit(monkeypatch, blueprint, decision)

    result = interview_service.submit_answer(
        object(), session_id, "I would reproduce the issue and inspect memory access."
    )

    assert result["action"] == "ADVANCE"
    assert result["current_question"].question == "How would you validate a communication protocol implementation?"
    assert result["current_question"].interviewer_message == ""
    assert result["current_question"].question_type == "MAIN"
    assert saved["next_state"]["completed_main_question_ids"][-1] == "TECHNICAL-01"
    assert saved["turn_number"] == 1


def test_probe_limit_is_enforced_by_backend(monkeypatch, blueprint):
    decision = LiveInterviewDecisionSchema(
        action="PROBE",
        reason="One more detail is needed.",
        follow_up_question="What instrumentation would you add to diagnose the fault?",
    )
    session_id, interview, saved = _setup_submit(monkeypatch, blueprint, decision)
    interview.runtime_state_json["probe_count"] = 2
    interview.runtime_state_json["version"] = 0

    result = interview_service.submit_answer(object(), session_id, "I would inspect the memory map.")

    assert result["action"] == "ADVANCE"
    assert result["current_question"].interviewer_message == ""
    assert result["current_question"].question_type == "MAIN"
    assert saved["next_state"]["probe_count"] == 0


def test_live_provider_failure_falls_back_to_next_planned_question(monkeypatch, blueprint):
    from app.ai.providers.errors import LLMTimeoutError

    session_id = uuid.uuid4()
    bank = flatten_question_bank(blueprint)
    state = create_initial_runtime_state(bank)
    state["asked_question_ids"].append("TECHNICAL-01")
    state["current_question"] = {
        **bank[1],
        "question_type": "MAIN",
        "main_question_number": 2,
        "parent_question_id": None,
    }
    interview = SimpleNamespace(
        status=InterviewStatus.IN_PROGRESS,
        runtime_state_json=state,
        runtime_version=0,
        planned_duration_minutes=30,
        difficulty=InterviewDifficulty.MEDIUM,
    )
    monkeypatch.setattr(interview_service.interview_repository, "get_by_id", lambda **_kwargs: interview)
    monkeypatch.setattr(interview_service.interview_blueprint_repository, "get_by_session_id", lambda **_kwargs: SimpleNamespace(blueprint_json=blueprint))
    monkeypatch.setattr(interview_service.conversation_turn_repository, "get_by_session_id", lambda **_kwargs: [])
    monkeypatch.setattr(interview_service, "decide_next_action", lambda _context: (_ for _ in ()).throw(LLMTimeoutError("timeout")))
    monkeypatch.setattr(interview_service.runtime_repository, "persist_answer_transition", lambda **_kwargs: True)

    result = interview_service.submit_answer(object(), session_id, "I would use a debugger.")

    assert result["interview_completed"] is False
    assert result["action"] == "ADVANCE"
    assert result["current_question"].interviewer_message == ""
    assert result["current_question"].question_type == "MAIN"


def test_final_turn_creates_qualitative_report_without_scores(monkeypatch, blueprint):
    from app.ai.schemas import LiveInterviewDecisionSchema

    single_question_blueprint = {
        "sections": [
            {
                "category": "TECHNICAL",
                "title": "Technical",
                "questions": [
                    {
                        "question": "Explain an embedded memory fault.",
                        "expected_topics": ["stack", "heap"],
                        "difficulty": "MEDIUM",
                    }
                ],
            }
        ]
    }
    session_id = uuid.uuid4()
    state = create_initial_runtime_state(flatten_question_bank(single_question_blueprint))
    interview = SimpleNamespace(
        status=InterviewStatus.IN_PROGRESS,
        runtime_state_json=state,
        runtime_version=0,
        planned_duration_minutes=30,
        difficulty=InterviewDifficulty.MEDIUM,
    )
    saved = {}
    monkeypatch.setattr(interview_service.interview_repository, "get_by_id", lambda **_kwargs: interview)
    monkeypatch.setattr(interview_service.interview_blueprint_repository, "get_by_session_id", lambda **_kwargs: SimpleNamespace(blueprint_json=single_question_blueprint))
    monkeypatch.setattr(interview_service.conversation_turn_repository, "get_by_session_id", lambda **_kwargs: [])
    monkeypatch.setattr(interview_service, "decide_next_action", lambda _context: LiveInterviewDecisionSchema(action="ADVANCE", reason="Done."))
    monkeypatch.setattr(interview_service.runtime_repository, "persist_answer_transition", lambda **kwargs: saved.update(kwargs) or True)

    result = interview_service.submit_answer(object(), session_id, "The stack stores local variables and call frames.")

    assert result["interview_completed"] is True
    assert result["report"]["overall_score"] is None
    assert result["report"]["technical_score"] is None
    assert result["report"]["recommendation"] == ""
    assert result["report"]["report_status"] == "PENDING"
    assert result["report"]["evaluation_status"] == "PENDING"
    assert result["report"]["strengths"] == []
    assert result["report"]["areas_for_improvement"] == []
    assert saved["completed"] is True
    assert saved["report"].overall_score is None
    assert saved["report"].report_json["report_status"] == "PENDING"
    assert saved["next_state"]["current_question"] is None


def test_submit_answer_rejects_empty_answer_before_calling_controller(monkeypatch, blueprint):
    session_id = uuid.uuid4()
    state = create_initial_runtime_state(flatten_question_bank(blueprint))
    interview = SimpleNamespace(status=InterviewStatus.IN_PROGRESS, runtime_state_json=state)
    monkeypatch.setattr(interview_service.interview_repository, "get_by_id", lambda **_kwargs: interview)
    monkeypatch.setattr(interview_service, "decide_next_action", lambda _context: pytest.fail("Controller must not run"))

    with pytest.raises(HTTPException) as exc_info:
        interview_service.submit_answer(object(), session_id, "   ")

    assert exc_info.value.status_code == 422


def test_begin_interview_recovers_legacy_in_progress_session(monkeypatch, blueprint):
    session_id = uuid.uuid4()
    session = SimpleNamespace(
        status=InterviewStatus.IN_PROGRESS,
        runtime_state_json=None,
        planned_duration_minutes=30,
    )
    captured = {}
    previous_turns = [
        SimpleNamespace(
            exchange_json={
                "question": "Tell me about a technical project you built.",
                "candidate_answer": "I built a sensor controller.",
            }
        )
    ]
    monkeypatch.setattr(
        interview_service.interview_repository,
        "get_by_id",
        lambda *_args, **_kwargs: session,
    )
    monkeypatch.setattr(
        interview_service.interview_blueprint_repository,
        "get_by_session_id",
        lambda **_kwargs: SimpleNamespace(blueprint_json=blueprint),
    )
    monkeypatch.setattr(
        interview_service.conversation_turn_repository,
        "get_by_session_id",
        lambda **_kwargs: previous_turns,
    )

    def initialize_legacy_runtime(**kwargs):
        captured.update(kwargs)
        return True

    monkeypatch.setattr(
        interview_service.runtime_repository,
        "initialize_legacy_runtime",
        initialize_legacy_runtime,
    )

    result = interview_service.begin_interview(object(), session_id)

    assert result.question == "How would you debug an intermittent memory fault?"
    assert result.turn_number == 2
    assert captured["runtime_state"]["completed_main_question_ids"] == ["INTRODUCTION-01"]
    assert captured["runtime_state"]["asked_question_ids"] == [
        "INTRODUCTION-01",
        "TECHNICAL-01",
    ]


def test_candidate_stop_request_ends_interview_even_if_action_is_advance(monkeypatch, blueprint):
    decision = LiveInterviewDecisionSchema(
        action="ADVANCE",
        reason="The candidate asked to stop.",
        candidate_requested_stop=True,
        interviewer_message="Understood. We'll finish here.",
    )
    session_id, _interview, saved = _setup_submit(monkeypatch, blueprint, decision)
    result = interview_service.submit_answer(object(), session_id, "I'd like to stop here.")

    assert result["interview_completed"] is True
    assert result["action"] == "END"
    assert result["report"]["report_status"] == "PENDING"
    assert saved["report"].report_json["evaluation_status"] == "PENDING"
    assert saved["completed"] is True


def test_topics_demonstrated_later_are_removed_from_known_gaps(monkeypatch, blueprint):
    decision = LiveInterviewDecisionSchema(
        action="ADVANCE",
        covered_topics=["memory debugging"],
        missing_topics=["memory debugging", "protocol testing"],
    )
    session_id, _interview, saved = _setup_submit(monkeypatch, blueprint, decision)

    interview_service.submit_answer(object(), session_id, "I would use a debugger and inspect memory.")

    assert saved["next_state"]["covered_topics"] == ["memory debugging"]
    assert saved["next_state"]["missing_topics"] == ["protocol testing"]
