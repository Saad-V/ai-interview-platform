import pytest
from pydantic import ValidationError

from app.ai.schemas import CandidateProfileSchema, InterviewBlueprintSchema, JobProfileSchema
from app.core.enums import InterviewDifficulty
from app.services import interview_blueprint_service


def _valid_blueprint_payload(duration=10, difficulty="EASY"):
    section_specs = [
        ("INTRODUCTION", "Introduction", 10, 1),
        ("PROJECTS", "Projects", 35, 1),
        ("TECHNICAL", "Technical", 35, 1),
        ("BEHAVIORAL", "Behavioral", 20, 1),
    ]
    criteria = [
        ("ACCURACY", 4),
        ("COVERAGE", 2),
        ("REASONING", 2),
        ("COMMUNICATION", 2),
    ]
    sections = []
    for category, title, weight, count in section_specs:
        sections.append({
            "category": category,
            "title": title,
            "objective": f"Assess {category.lower()} skills.",
            "weight": weight,
            "questions": [
                {
                    "question": f"Explain an example relevant to {category.lower()}.",
                    "difficulty": difficulty,
                    "expected_topics": ["A relevant concept"],
                    "follow_up_questions": [],
                    "max_score": 10,
                    "evaluation_points": [
                        {
                            "criterion_id": criterion_id,
                            "criterion": criterion_id.title(),
                            "description": f"Assess {criterion_id.lower()} in the answer.",
                            "max_score": max_score,
                        }
                        for criterion_id, max_score in criteria
                    ],
                }
                for _ in range(count)
            ],
        })
    return {
        "design_version": "rubric-v1",
        "rubric_version": "rubric-v1",
        "duration_minutes": duration,
        "difficulty": difficulty,
        "overall_focus": ["Relevant fundamentals"],
        "interview_instructions": "Answer with clear examples.",
        "sections": sections,
    }


def test_generate_blueprint_validates_duration_and_difficulty(monkeypatch):
    expected = InterviewBlueprintSchema.model_validate(_valid_blueprint_payload())
    captured = {}

    def fake_generate(**kwargs):
        captured.update(kwargs)
        return expected

    monkeypatch.setattr(
        interview_blueprint_service,
        "generate_structured_output",
        fake_generate,
    )

    result = interview_blueprint_service.generate_interview_blueprint(
        candidate_profile=CandidateProfileSchema(summary="Candidate summary"),
        job_profile=JobProfileSchema(role="Embedded Systems Engineer"),
        duration_minutes=10,
        difficulty=InterviewDifficulty.EASY,
    )

    assert result is expected
    assert captured["task"] == "preparation"
    assert captured["max_output_tokens"] == interview_blueprint_service.settings.sarvam_blueprint_max_output_tokens
    assert captured["response_schema"] is InterviewBlueprintSchema


def test_generate_blueprint_fails_early_when_duration_does_not_match(monkeypatch):
    wrong_duration = InterviewBlueprintSchema.model_validate(
        _valid_blueprint_payload(duration=10)
    )
    monkeypatch.setattr(
        interview_blueprint_service,
        "generate_structured_output",
        lambda **_kwargs: wrong_duration,
    )

    with pytest.raises(ValueError, match="duration does not match"):
        interview_blueprint_service.generate_interview_blueprint(
            candidate_profile=CandidateProfileSchema(summary="Candidate summary"),
            job_profile=JobProfileSchema(role="Embedded Systems Engineer"),
            duration_minutes=30,
            difficulty=InterviewDifficulty.EASY,
        )


def test_blueprint_schema_completes_a_missing_rubric_criterion():
    payload = _valid_blueprint_payload()
    question = payload["sections"][0]["questions"][0]
    question["evaluation_points"] = [
        point
        for point in question["evaluation_points"]
        if point["criterion_id"] != "COVERAGE"
    ]

    blueprint = InterviewBlueprintSchema.model_validate(payload)
    completed = blueprint.sections[0].questions[0].evaluation_points

    assert len(completed) == 4
    coverage = next(point for point in completed if point.criterion_id.value == "COVERAGE")
    assert coverage.max_score == 2
    assert coverage.criterion == "Coverage"
    assert "expected topics" in coverage.description


def test_blueprint_schema_uses_backend_owned_rubric_maximums():
    payload = _valid_blueprint_payload()
    question = payload["sections"][0]["questions"][0]
    question["evaluation_points"][0]["max_score"] = 99

    blueprint = InterviewBlueprintSchema.model_validate(payload)
    accuracy = next(
        point
        for point in blueprint.sections[0].questions[0].evaluation_points
        if point.criterion_id.value == "ACCURACY"
    )

    assert accuracy.max_score == 4


def test_blueprint_schema_deduplicates_rows_and_completes_missing_criterion():
    payload = _valid_blueprint_payload()
    question = payload["sections"][0]["questions"][0]
    question["evaluation_points"][1]["criterion_id"] = "ACCURACY"

    blueprint = InterviewBlueprintSchema.model_validate(payload)
    completed = blueprint.sections[0].questions[0].evaluation_points
    criterion_ids = [point.criterion_id.value for point in completed]

    assert len(criterion_ids) == 4
    assert set(criterion_ids) == {"ACCURACY", "COVERAGE", "REASONING", "COMMUNICATION"}
