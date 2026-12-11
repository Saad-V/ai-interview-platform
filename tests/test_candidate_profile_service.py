from unittest.mock import Mock

from app.ai.schemas import CandidateProfileSchema, JobProfileSchema
from app.services import candidate_profile_service, job_profile_service


def test_candidate_profile_uses_resume_text(monkeypatch):
    profile = CandidateProfileSchema(skills=["Python"])
    generate = Mock(return_value=profile)
    monkeypatch.setattr(candidate_profile_service, "generate_structured_output", generate)

    assert candidate_profile_service.generate_candidate_profile("Built a sample Python API.") == profile
    assert generate.call_args.kwargs["response_schema"] is CandidateProfileSchema
    assert "Built a sample Python API." in generate.call_args.kwargs["user_prompt"]


def test_job_profile_uses_description_text(monkeypatch):
    profile = JobProfileSchema(role="Backend Engineer")
    generate = Mock(return_value=profile)
    monkeypatch.setattr(job_profile_service, "generate_structured_output", generate)

    assert job_profile_service.generate_job_profile("Maintain a sample API.") == profile
    assert generate.call_args.kwargs["response_schema"] is JobProfileSchema
    assert "Maintain a sample API." in generate.call_args.kwargs["user_prompt"]
