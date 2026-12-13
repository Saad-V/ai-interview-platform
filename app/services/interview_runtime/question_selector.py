"""Deterministic selection of the next planned interview question."""

from __future__ import annotations

import re
from collections import Counter
from typing import Any


# Only remove standalone lead-ins. A phrase inside a question can be meaningful.
_LEAD_IN = re.compile(
    r"^(?:thanks|thank you|thanks? for (?:explaining|sharing|clarifying) that|"
    r"thank you for (?:explaining|sharing|clarifying) that|that makes sense|"
    r"got it|understood|great|interesting|good answer|okay|ok|"
    r"let['’]s (?:explore another area|move to another area|explore that a little more))"
    r"(?:[.!,:;…–—-]+\s*|$)", re.IGNORECASE,
)


def direct_question(text: str) -> str:
    """Keep the substantive wording, including any candidate-specific setup."""
    remaining = text.strip()
    while match := _LEAD_IN.match(remaining):
        remaining = remaining[match.end():]
    return remaining


def _normalize(value: str) -> str:
    return " ".join(re.findall(r"\w+", value.casefold()))


def repeated_question(question: str, previous: list[str]) -> bool:
    normalized = _normalize(question)
    words = set(normalized.split())
    for old in previous:
        other = _normalize(old)
        other_words = set(other.split())
        if normalized == other or (len(words) >= 6 and len(words & other_words) / len(words | other_words) >= 0.85):
            return True
    return False


def grounded_followup(followup: str, question: dict[str, Any], answer: str) -> bool:
    common = {"about", "after", "also", "and", "answer", "because", "before", "can", "could", "describe",
              "does", "explain", "example", "for", "from", "how", "into", "may", "one", "out", "please",
              "some", "that", "the", "their", "them", "there", "these", "this", "those", "use", "was",
              "were", "what", "when", "where", "which", "will", "with", "would", "you", "your"}
    def terms(value):
        return {word for word in _normalize(value).split() if len(word) >= 3 and word not in common}

    context = " ".join([question["question"], *question.get("expected_topics", []), answer])
    return bool(terms(followup) & terms(context))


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
                    "question": direct_question(str(question["question"])) or str(question["question"]),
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
    recent_questions: list[str] | None = None,
    prioritize_coverage: bool = False,
) -> dict[str, Any] | None:
    """Choose an unasked question, prioritizing gaps and uncovered topics.

    The original blueprint order is the deterministic tie-breaker. This keeps
    the model out of the question-selection hot path while still allowing the
    live controller's observed gaps to influence the next question.
    """
    asked = set(asked_question_ids)
    covered = {_normalize(topic) for topic in covered_topics if _normalize(topic)}
    missing = {_normalize(topic) for topic in missing_topics if _normalize(topic)}
    asked_text = [item["question"] for item in question_bank if item["question_id"] in asked]
    asked_text.extend(recent_questions or [])
    section_counts = Counter(item["section_category"] for item in question_bank if item["question_id"] in asked)
    candidates = [(index, item) for index, item in enumerate(question_bank)
                  if item["question_id"] not in asked and not repeated_question(item["question"], asked_text)]
    if not candidates:
        return None

    def rank(candidate):
        index, item = candidate
        topics = [str(topic) for topic in item.get("expected_topics", [])]
        missing_score = _topic_overlap(topics, missing)
        uncovered_score = sum(
            1 for topic in topics
            if _normalize(topic) and _normalize(topic) not in covered
        )
        coverage = -section_counts[item["section_category"]]
        return (coverage if prioritize_coverage else 0, missing_score * 5 + uncovered_score, coverage, -index)

    return max(candidates, key=rank)[1]
