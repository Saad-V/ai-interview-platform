"""Deterministic selection of the next planned interview question."""

from __future__ import annotations

import re
from typing import Any


def _normalize(value: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", value.casefold()))


def flatten_question_bank(blueprint: dict[str, Any]) -> list[dict[str, Any]]:
    """Flatten the validated blueprint and assign stable backend-owned IDs."""
    result: list[dict[str, Any]] = []
    for section in blueprint.get("sections", []):
        category = str(section.get("category") or section.get("title") or "SECTION")
        section_title = str(section.get("title") or category.title())
        for index, question in enumerate(section.get("questions", []), start=1):
            result.append(
                {
                    "question_id": f"{category.upper()}-{index:02d}",
                    "section_category": category.upper(),
                    "section_title": section_title,
                    "question": str(question["question"]),
                    "difficulty": str(question.get("difficulty", "MEDIUM")),
                    "expected_topics": list(question.get("expected_topics") or []),
                    "follow_up_questions": list(question.get("follow_up_questions") or []),
                }
            )
    if not result:
        raise ValueError("The interview blueprint does not contain any questions.")
    return result


def _topic_overlap(expected_topics: list[str], target_topics: set[str]) -> int:
    score = 0
    for topic in expected_topics:
        normalized = _normalize(str(topic))
        if not normalized:
            continue
        topic_tokens = set(normalized.split())
        if normalized in target_topics or any(
            normalized in target or target in normalized for target in target_topics
        ):
            score += 3
        elif topic_tokens & {token for target in target_topics for token in target.split()}:
            score += 1
    return score


def select_next_question(
    question_bank: list[dict[str, Any]],
    *,
    asked_question_ids: list[str],
    covered_topics: list[str],
    missing_topics: list[str],
) -> dict[str, Any] | None:
    """Choose an unasked question, prioritizing gaps and uncovered topics.

    The original blueprint order is the deterministic tie-breaker. This keeps
    the model out of the question-selection hot path while still allowing the
    live controller's observed gaps to influence the next question.
    """
    asked = set(asked_question_ids)
    covered = {_normalize(topic) for topic in covered_topics if _normalize(topic)}
    missing = {_normalize(topic) for topic in missing_topics if _normalize(topic)}
    candidates = [item for item in question_bank if item["question_id"] not in asked]
    if not candidates:
        return None

    def rank(item: dict[str, Any]) -> tuple[int, int]:
        topics = [str(topic) for topic in item.get("expected_topics", [])]
        missing_score = _topic_overlap(topics, missing)
        uncovered_score = sum(
            1 for topic in topics
            if _normalize(topic) and _normalize(topic) not in covered
        )
        return (missing_score * 5 + uncovered_score, -question_bank.index(item))

    return max(candidates, key=rank)
