import pytest

from app.ai.providers.errors import LLMInvalidResponseError
from app.ai.schemas import AnswerEvaluationSchema, CriterionEvaluationSchema
from app.core.interview_design import RubricCriterionId
from app.services import answer_evaluation_service


def _question() -> dict:
    return {
        "question": "Explain a database integrity decision.",
        "difficulty": "EASY",
        "expected_topics": ["Constraints", "validation"],
        "evaluation_points": [
            {
                "criterion_id": criterion_id.value,
                "criterion": criterion_id.value.title(),
                "description": f"Assess {criterion_id.value.lower()}.",
                "max_score": maximum_score,
            }
            for criterion_id, maximum_score in (
                (RubricCriterionId.ACCURACY, 4),
                (RubricCriterionId.COVERAGE, 2),
                (RubricCriterionId.REASONING, 2),
                (RubricCriterionId.COMMUNICATION, 2),
            )
        ],
    }


def _evaluation() -> AnswerEvaluationSchema:
    return AnswerEvaluationSchema(
        criteria=[
            CriterionEvaluationSchema(
                criterion_id=RubricCriterionId.ACCURACY,
                awarded_score=3,
                evidence="I used foreign keys",
            ),
            CriterionEvaluationSchema(
                criterion_id=RubricCriterionId.COVERAGE,
                awarded_score=1,
                evidence="I used foreign keys",
            ),
            CriterionEvaluationSchema(
                criterion_id=RubricCriterionId.REASONING,
                awarded_score=1,
                evidence="to enforce integrity",
            ),
            CriterionEvaluationSchema(
                criterion_id=RubricCriterionId.COMMUNICATION,
                awarded_score=2,
                evidence="I used foreign keys",
            ),
        ],
        feedback="A relevant example.",
        suggested_improvement="Add a concrete result.",
    )


def test_evaluate_answer_computes_and_persists_auditable_scores(monkeypatch):
    monkeypatch.setattr(
        answer_evaluation_service,
        "generate_structured_output",
        lambda **_kwargs: _evaluation(),
    )

    result = answer_evaluation_service.evaluate_answer(
        question=_question(),
        candidate_answer="I used foreign keys to enforce integrity.",
    )

    assert result.awarded_score == 7
    assert result.maximum_score == 10
    assert result.technical_score == 5
    assert result.communication_score == 2
    assert result.score_percentage == 70
    assert result.technical_percentage == 62.5
    assert result.communication_percentage == 100
    assert result.criteria[0].evidence == "I used foreign keys"


def test_evaluate_answer_rejects_unverifiable_evidence(monkeypatch):
    evaluation = _evaluation()
    evaluation.criteria[0].evidence = "I implemented robust transaction controls."
    monkeypatch.setattr(
        answer_evaluation_service,
        "generate_structured_output",
        lambda **_kwargs: evaluation,
    )

    with pytest.raises(LLMInvalidResponseError, match="could not be verified"):
        answer_evaluation_service.evaluate_answer(
            question=_question(),
            candidate_answer="I used foreign keys to enforce integrity.",
        )


def test_evaluate_answer_rejects_points_without_evidence(monkeypatch):
    evaluation = _evaluation()
    evaluation.criteria[0].evidence = "Not present in the answer."
    monkeypatch.setattr(
        answer_evaluation_service,
        "generate_structured_output",
        lambda **_kwargs: evaluation,
    )

    with pytest.raises(LLMInvalidResponseError, match="could not be verified"):
        answer_evaluation_service.evaluate_answer(
            question=_question(),
            candidate_answer="No database detail.",
        )


def test_evaluate_answer_accepts_multiple_verbatim_coverage_excerpts(monkeypatch):
    evaluation = _evaluation()
    evaluation.criteria[1].evidence = (
        "I used foreign keys... to enforce integrity."
    )
    monkeypatch.setattr(
        answer_evaluation_service,
        "generate_structured_output",
        lambda **_kwargs: evaluation,
    )

    result = answer_evaluation_service.evaluate_answer(
        question=_question(),
        candidate_answer="I used foreign keys to enforce integrity.",
    )

    assert result.criteria[1].evidence == (
        "I used foreign keys... to enforce integrity."
    )


def test_evaluate_answer_retries_invalid_evidence_once(monkeypatch):
    invalid = _evaluation()
    invalid.criteria[1].evidence = "The candidate covered all expected concepts."
    valid = _evaluation()
    calls = []

    def fake_generate(**kwargs):
        calls.append(kwargs)
        return invalid if len(calls) == 1 else valid

    monkeypatch.setattr(
        answer_evaluation_service,
        "generate_structured_output",
        fake_generate,
    )

    result = answer_evaluation_service.evaluate_answer(
        question=_question(),
        candidate_answer="I used foreign keys to enforce integrity.",
    )

    assert result.awarded_score == 7
    assert len(calls) == 2
    assert "COVERAGE" in calls[1]["user_prompt"]


def test_evaluate_answer_rejects_evidence_excerpts_out_of_order(monkeypatch):
    evaluation = _evaluation()
    evaluation.criteria[1].evidence = (
        "to enforce integrity... I used foreign keys"
    )
    monkeypatch.setattr(
        answer_evaluation_service,
        "generate_structured_output",
        lambda **_kwargs: evaluation,
    )

    with pytest.raises(LLMInvalidResponseError):
        answer_evaluation_service.evaluate_answer(
            question=_question(),
            candidate_answer="I used foreign keys to enforce integrity.",
        )


def test_background_evaluation_uses_evaluation_model_and_dedicated_token_budget(monkeypatch):
    captured = []
    monkeypatch.setattr(
        answer_evaluation_service.settings,
        "sarvam_evaluation_max_output_tokens",
        4096,
    )

    def fake_generate(**kwargs):
        captured.append(kwargs)
        return _evaluation()

    monkeypatch.setattr(
        answer_evaluation_service,
        "generate_structured_output",
        fake_generate,
    )

    answer_evaluation_service.evaluate_answer(
        question=_question(),
        candidate_answer="I used foreign keys to enforce integrity.",
        allow_unverified_evidence=True,
    )

    assert len(captured) == 1
    assert captured[0]["task"] == "evaluation"
    assert captured[0]["max_output_tokens"] == 4096


def test_background_evaluation_does_not_spend_a_second_call_repairing_evidence(monkeypatch):
    invalid = _evaluation()
    invalid.criteria[1].evidence = "The candidate covered every expected concept."
    calls = []

    def fake_generate(**kwargs):
        calls.append(kwargs)
        return invalid

    monkeypatch.setattr(
        answer_evaluation_service,
        "generate_structured_output",
        fake_generate,
    )

    result = answer_evaluation_service.evaluate_answer(
        question=_question(),
        candidate_answer="I used foreign keys to enforce integrity.",
        allow_unverified_evidence=True,
    )

    assert len(calls) == 1
    coverage = next(item for item in result.criteria if item.criterion_id == "COVERAGE")
    assert coverage.awarded_score == 1
    assert coverage.evidence_verified is False
    assert coverage.evidence == "Evidence excerpt could not be verified against the answer."


def test_answer_evaluation_schema_enforces_compact_output_limits():
    from pydantic import ValidationError

    evaluation = _evaluation()
    evaluation.strengths = ["A" * 181]
    with pytest.raises(ValidationError):
        answer_evaluation_service.AnswerEvaluationSchema.model_validate(
            evaluation.model_dump()
        )
