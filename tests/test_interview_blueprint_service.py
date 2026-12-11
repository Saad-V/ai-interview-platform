from unittest.mock import Mock

import pytest

from app.ai.schemas import CandidateProfileSchema, InterviewBlueprintSchema, JobProfileSchema
from app.core.enums import InterviewDifficulty
from app.services import interview_blueprint_service


@pytest.mark.parametrize(
    ("duration", "difficulty", "error"),
    [(10, InterviewDifficulty.EASY, None),
     (20, InterviewDifficulty.EASY, "duration"),
     (10, InterviewDifficulty.MEDIUM, "difficulty")],
)
def test_generated_blueprint_must_match_session(monkeypatch, duration, difficulty, error):
    # Schema validation is covered independently in test_interview_design.
    blueprint = InterviewBlueprintSchema.model_construct(duration_minutes=duration, difficulty=difficulty)
    generate = Mock(return_value=blueprint)
    monkeypatch.setattr(interview_blueprint_service, "generate_structured_output", generate)
    request = {
        "candidate_profile": CandidateProfileSchema(skills=["Python"]),
        "job_profile": JobProfileSchema(role="Backend Engineer"),
        "duration_minutes": 10,
        "difficulty": InterviewDifficulty.EASY,
    }

    if error is None:
        assert interview_blueprint_service.generate_interview_blueprint(**request) == blueprint
    else:
        with pytest.raises(ValueError, match=error):
            interview_blueprint_service.generate_interview_blueprint(**request)

    assert generate.call_args.kwargs["response_schema"] is InterviewBlueprintSchema
