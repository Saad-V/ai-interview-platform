import re

from app.ai.schemas import AnswerEvaluationSchema
from app.ai.llm import generate_structured_output
from app.ai.prompts import (
    INTERVIEW_EVALUATION_SYSTEM_PROMPT,
    build_answer_evaluation_prompt,
)
from app.ai.providers.errors import LLMInvalidResponseError
from app.core.config import settings
from app.core.interview_design import RUBRIC_VERSION, RUBRIC_MAX_SCORES
from app.schemas.interview_history import AuditedAnswerEvaluation


NOT_PRESENT_EVIDENCE = "Not present in the answer."


def _normalize_text(text: str) -> str:
    """Normalize harmless formatting differences without paraphrasing text."""
    return " ".join(text.casefold().split())


def _evidence_matches(candidate_answer: str, evidence: str) -> bool:
    """Check verbatim excerpts against the answer.

    Multiple excerpts may be separated by ellipses. Excerpts must appear
    in the same order as in the candidate answer.
    """
    if not isinstance(evidence, str) or not evidence.strip():
        return False

    if evidence.strip().casefold() == NOT_PRESENT_EVIDENCE.casefold():
        return False

    normalized_answer = _normalize_text(candidate_answer)

    raw_excerpts = re.split(r"(?:\.{3,}|…+)", evidence)

    excerpts = [
        _normalize_text(part.strip().strip("\"'“”‘’")).strip(
            " \t\r\n.,;:!?"
        )
        for part in raw_excerpts
    ]

    excerpts = [part for part in excerpts if part]

    if not excerpts:
        return False

    cursor = 0

    for excerpt in excerpts:
        position = normalized_answer.find(excerpt, cursor)

        if position < 0:
            return False

        cursor = position + len(excerpt)

    return True


def _get_evidence_error(evaluation, candidate_answer: str) -> str | None:
    """Return the first criterion with evidence that cannot be audited."""
    for criterion in evaluation.criteria:
        criterion_id = criterion.criterion_id.value
        evidence = (criterion.evidence or "").strip()

        if evidence.casefold() == NOT_PRESENT_EVIDENCE.casefold():
            if criterion.awarded_score > 0:
                return criterion_id
            continue

        if not _evidence_matches(candidate_answer, evidence):
            return criterion_id

    return None


def evaluate_answer(
    *,
    question: dict,
    candidate_answer: str,
    allow_unverified_evidence: bool = False,
) -> AuditedAnswerEvaluation:

    user_prompt = build_answer_evaluation_prompt(
        question=question,
        candidate_answer=candidate_answer,
    )

    # Background evaluation must never make a second full model call just to
    # repair evidence formatting. Unverifiable quotes are scrubbed below.
    attempts = 1 if allow_unverified_evidence else 2
    for attempt in range(attempts):
        evaluation: AnswerEvaluationSchema = generate_structured_output(
            system_prompt=INTERVIEW_EVALUATION_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            response_schema=AnswerEvaluationSchema,
            temperature=0.0,
            task="evaluation",
            max_output_tokens=settings.sarvam_evaluation_max_output_tokens,
        )

        invalid_criterion = _get_evidence_error(
            evaluation,
            candidate_answer,
        )

        if invalid_criterion is None:
            break

        if attempt == 0:
            user_prompt += f"""

CORRECTION REQUIRED:

Your previous evaluation failed evidence validation for:
{invalid_criterion}

Regenerate the complete JSON evaluation.

STRICT EVIDENCE RULES:
1. Evidence must be copied verbatim from the candidate answer.
2. Prefer ONE short, contiguous excerpt for each criterion.
3. Do not paraphrase, summarize, explain, or invent evidence.
4. Preserve the candidate's actual wording.
5. Do not add ellipses unless separating two independently copied excerpts.
6. This applies to COVERAGE and COMMUNICATION too.
7. If no supporting quote exists, use exactly:
   "Not present in the answer."
   In that case, the awarded score must be zero.

Do not change the response schema.
"""
        elif not allow_unverified_evidence:
            raise LLMInvalidResponseError(
                "The evaluation model repeatedly returned evidence that "
                "could not be verified against the candidate answer "
                f"({invalid_criterion})."
            )
        # In asynchronous mode, preserve the model's rubric assessment but
        # scrub unverifiable quotations below. A quote failure must not discard
        # an otherwise usable answer evaluation or block the final report.

    expected_criteria = {
        point["criterion_id"]: point
        for point in question["evaluation_points"]
    }

    evaluated_criteria = {}

    for criterion in evaluation.criteria:
        criterion_id = criterion.criterion_id.value

        if criterion_id in evaluated_criteria:
            raise LLMInvalidResponseError(
                f"Evaluation returned duplicate rubric criterion {criterion_id}."
            )

        if criterion_id not in expected_criteria:
            raise LLMInvalidResponseError(
                f"Evaluation returned unexpected rubric criterion {criterion_id}."
            )

        rubric_point = expected_criteria[criterion_id]
        maximum_score = RUBRIC_MAX_SCORES[criterion_id]

        if criterion.awarded_score > maximum_score:
            raise LLMInvalidResponseError(
                f"Evaluation score exceeds the {maximum_score}-point "
                f"limit for {criterion_id}."
            )

        evidence = (criterion.evidence or "").strip()
        absent_evidence = evidence.casefold() == NOT_PRESENT_EVIDENCE.casefold()
        evidence_verified = (
            absent_evidence and criterion.awarded_score == 0
        ) or _evidence_matches(candidate_answer, evidence)

        if not evidence_verified:
            if not allow_unverified_evidence:
                raise LLMInvalidResponseError(
                    f"Evaluation returned unverifiable evidence for {criterion_id}."
                )
            # Never persist or display a fabricated quotation. The rubric score
            # remains available, explicitly marked as lacking a verified quote.
            evidence = "Evidence excerpt could not be verified against the answer."

        evaluated_criteria[criterion_id] = {
            "criterion_id": criterion_id,
            "criterion": rubric_point["criterion"],
            "description": rubric_point["description"],
            "maximum_score": maximum_score,
            "awarded_score": criterion.awarded_score,
            "evidence": evidence,
            "evidence_verified": evidence_verified,
        }

    if set(evaluated_criteria) != set(RUBRIC_MAX_SCORES):
        raise LLMInvalidResponseError(
            "Evaluation must score every rubric criterion exactly once."
        )

    ordered_criteria = [
        evaluated_criteria[criterion_id]
        for criterion_id in RUBRIC_MAX_SCORES
    ]

    awarded_score = sum(
        item["awarded_score"]
        for item in ordered_criteria
    )

    technical_score = sum(
        item["awarded_score"]
        for item in ordered_criteria
        if item["criterion_id"] != "COMMUNICATION"
    )

    communication_score = evaluated_criteria["COMMUNICATION"]["awarded_score"]

    return AuditedAnswerEvaluation(
        rubric_version=RUBRIC_VERSION,
        awarded_score=awarded_score,
        maximum_score=sum(RUBRIC_MAX_SCORES.values()),
        technical_score=technical_score,
        communication_score=communication_score,
        score_percentage=round(
            awarded_score * 100 / sum(RUBRIC_MAX_SCORES.values()),
            2,
        ),
        technical_percentage=round(
            technical_score * 100 / sum(
                RUBRIC_MAX_SCORES[criterion_id]
                for criterion_id in RUBRIC_MAX_SCORES
                if criterion_id != "COMMUNICATION"
            ),
            2,
        ),
        communication_percentage=round(
            communication_score * 100 / RUBRIC_MAX_SCORES["COMMUNICATION"],
            2,
        ),
        criteria=ordered_criteria,
        feedback=evaluation.feedback,
        strengths=evaluation.strengths,
        weaknesses=evaluation.weaknesses,
        missing_topics=evaluation.missing_topics,
        suggested_improvement=evaluation.suggested_improvement,
    )