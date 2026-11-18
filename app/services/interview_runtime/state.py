"""Creation and serialization helpers for persistent interview runtime state."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.schemas.interview_runtime_schema import QuestionResponse

RUNTIME_STATE_VERSION = 1


def create_initial_runtime_state(question_bank: list[dict[str, Any]]) -> dict[str, Any]:
    first = question_bank[0]
    return {
        "schema_version": RUNTIME_STATE_VERSION,
        "version": 0,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "turn_number": 1,
        "current_question": {
            **first,
            "question_type": "MAIN",
            "main_question_number": 1,
            "parent_question_id": None,
        },
        "asked_question_ids": [first["question_id"]],
        "completed_main_question_ids": [],
        "covered_topics": [],
        "missing_topics": [],
        "probe_count": 0,
        "clarification_count": 0,
        "consecutive_followups": 0,
        "follow_up_count": 0,
        "total_main_questions": len(question_bank),
    }


def question_response(state: dict[str, Any], *, action: str) -> QuestionResponse:
    current = state["current_question"]
    return QuestionResponse(
        turn_number=state["turn_number"],
        section_title=current["section_title"],
        question=current["question"],
        question_type=current["question_type"],
        main_question_number=current["main_question_number"],
        main_questions_completed=len(state["completed_main_question_ids"]),
        total_main_questions=state["total_main_questions"],
        action=action,
        interviewer_message=current.get("interviewer_message", ""),
    )


def elapsed_seconds(state: dict[str, Any]) -> int:
    started_at = datetime.fromisoformat(state["started_at"])
    if started_at.tzinfo is None:
        started_at = started_at.replace(tzinfo=timezone.utc)
    return max(0, int((datetime.now(timezone.utc) - started_at).total_seconds()))
