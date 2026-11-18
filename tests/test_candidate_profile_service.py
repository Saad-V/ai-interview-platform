from app.ai.schemas import CandidateProfileSchema
from app.services import candidate_profile_service


def test_generate_candidate_profile_uses_structured_provider(monkeypatch):
    captured = {}

    def fake_generate(**kwargs):
        captured.update(kwargs)
        return CandidateProfileSchema(
            summary="Final-year engineering student.",
            skills=["C", "Embedded C"],
        )

    monkeypatch.setattr(
        candidate_profile_service,
        "generate_structured_output",
        fake_generate,
    )

    result = candidate_profile_service.generate_candidate_profile(
        "Skills: C, Embedded C"
    )

    assert result.skills == ["C", "Embedded C"]
    assert captured["response_schema"] is CandidateProfileSchema
    assert captured["task"] == "preparation"
    assert "Skills: C, Embedded C" in captured["user_prompt"]
