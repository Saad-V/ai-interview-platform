"""Creation and serialization helpers for persistent interview runtime state."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from collections import Counter
from typing import Any

from app.schemas.interview_runtime_schema import QuestionResponse
from app.core.config import settings
from app.services.interview_runtime.question_selector import direct_question
from app.core.interview_design import SECTION_WEIGHTS, section_question_counts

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
        "asked_followups": [],
        "total_main_questions": len(question_bank),
        "section_totals": dict(Counter(row["section_category"] for row in question_bank if "section_category" in row)),
    }


def question_response(state: dict[str, Any], *, action: str, duration_minutes: int | None = None) -> QuestionResponse:
    current = state["current_question"]
    completed = state["completed_main_question_ids"]
    totals = state.get("section_totals")
    if totals is None and state["total_main_questions"] >= len(SECTION_WEIGHTS):
        totals = section_question_counts(state["total_main_questions"])
    # JSON object keys can be reordered by the database on resume.
    totals = totals or {}
    categories = [category for category in SECTION_WEIGHTS if category in totals]
    categories.extend(category for category in totals if category not in SECTION_WEIGHTS)
    by_section = Counter(question_id.rpartition("-")[0] for question_id in completed)
    return QuestionResponse(
        turn_number=state["turn_number"],
        section_title=current["section_title"],
        question=direct_question(current["question"]) or current["question"],
        question_type=current["question_type"],
        main_question_number=current["main_question_number"],
        main_questions_completed=len(completed),
        total_main_questions=state["total_main_questions"],
        action=action,
        question_id=current["question_id"],
        runtime_version=state["version"],
        deadline_at=started_at(state) + timedelta(minutes=duration_minutes) if duration_minutes is not None else None,
        managed_tts=bool(settings.inworld_api_key),
        managed_speech=bool(settings.sarvam_speech_enabled and settings.sarvam_api_key),
        section_category=current.get("section_category"),
        sections=[(category, by_section[category], totals[category]) for category in categories],
    )


def started_at(state: dict[str, Any]) -> datetime:
    value = datetime.fromisoformat(state["started_at"])
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def elapsed_seconds(state: dict[str, Any]) -> int:
    return max(0, int((datetime.now(timezone.utc) - started_at(state)).total_seconds()))
