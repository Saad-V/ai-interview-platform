"""HTTP integration tests against PostgreSQL, with simulated Gemini responses.

Set AIIN_TEST_DATABASE_URL to a disposable PostgreSQL database. Each test uses
its own schema and independent connections for requests and verification.
"""

import os
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from google.genai import errors
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.ai import llm
from app.ai.schemas import (
    AnswerEvaluationSchema,
    CandidateProfileSchema,
    InterviewReportNarrativeSchema,
    JobProfileSchema,
)
from app.core.config import settings
from app.core.enums import InterviewDifficulty, InterviewStatus
from app.core.interview_design import RUBRIC_MAX_SCORES, RUBRIC_VERSION
from app.core.security import create_access_token
from app.db.base import Base
from app.db.dependencies import get_db
from app.main import app
from app.models import (
    CandidateProfile,
    ConversationTurn,
    InterviewBlueprint,
    InterviewSession,
    JobDescription,
    JobProfile,
    Resume,
    User,
)
from app.services import interview_service


ANSWER = "I used foreign keys."


def blueprint():
    return {
        "rubric_version": RUBRIC_VERSION,
        "sections": [{
            "title": "Technical",
            "questions": [
                {
                    "question": f"Question {number}: Explain database integrity.",
                    "difficulty": "MEDIUM",
                    "expected_topics": ["Constraints"],
                    "evaluation_points": [
                        {"criterion_id": criterion, "criterion": criterion,
                         "description": "Assess the answer.", "max_score": maximum}
                        for criterion, maximum in RUBRIC_MAX_SCORES.items()
                    ],
                }
                for number in (1, 2)
            ],
        }],
    }


@pytest.fixture
def postgres():
    url = os.getenv("AIIN_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set AIIN_TEST_DATABASE_URL to run PostgreSQL integration tests.")
    assert make_url(url).get_backend_name() == "postgresql"
    schema = f"lifecycle_{uuid.uuid4().hex}"
    admin = create_engine(url)
    with admin.begin() as connection:
        connection.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_engine(url, connect_args={"options": f"-c search_path={schema}"})
    try:
        Base.metadata.create_all(engine)
        yield engine
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


@pytest.fixture
def interview(postgres, monkeypatch):
    def get_test_db():
        with Session(postgres, autoflush=False) as db:
            yield db

    monkeypatch.setitem(app.dependency_overrides, get_db, get_test_db)
    monkeypatch.setattr(settings, "jwt_secret_key", "local-lifecycle-testing-secret-only")
    with Session(postgres) as db:
        owner = User(email="owner@example.test", hashed_password="unused")
        other = User(email="other@example.test", hashed_password="unused")
        session = InterviewSession(
            user=owner, status=InterviewStatus.IN_PROGRESS,
            difficulty=InterviewDifficulty.MEDIUM, planned_duration_minutes=10,
            interview_blueprint=InterviewBlueprint(blueprint_json=blueprint(), model_used="test"),
            candidate_profile=CandidateProfile(profile_json={}),
            job_profile=JobProfile(profile_json={}),
            resume=Resume(original_filename="resume.pdf", storage_path="resume.pdf",
                          storage_provider="local", mime_type="application/pdf", file_size=1),
            job_description=JobDescription(original_filename="job.pdf", storage_path="job.pdf",
                                           mime_type="application/pdf", file_size=1),
        )
        db.add_all([session, other])
        db.flush()
        session_id = session.id
        owner_headers = {"Authorization": f"Bearer {create_access_token(str(owner.id))}"}
        other_headers = {"Authorization": f"Bearer {create_access_token(str(other.id))}"}
        db.commit()

    with TestClient(app, raise_server_exceptions=False) as client:
        yield client, session_id, owner_headers, other_headers


@pytest.fixture
def gemini(monkeypatch):
    monkeypatch.setattr(settings, "ai_provider", "gemini")
    monkeypatch.setattr(settings, "gemini_api_key", "dummy")
    def generate(*, response_schema, **kwargs):
        if response_schema is InterviewReportNarrativeSchema:
            return response_schema(summary="Used constraints.")
        assert response_schema is AnswerEvaluationSchema
        return response_schema(
            criteria=[
                {"criterion_id": criterion, "awarded_score": 1, "evidence": "foreign keys"}
                for criterion in RUBRIC_MAX_SCORES
            ],
            feedback="Relevant answer.",
            suggested_improvement="Include a second example.",
        )

    provider = Mock(side_effect=generate)
    monkeypatch.setattr(llm, "_try_generate", provider)
    return provider


def submit(interview, turn_number, answer=ANSWER):
    client, session_id, headers, _ = interview
    return client.post(
        f"/api/v1/interview-sessions/{session_id}/answer",
        headers=headers,
        json={"answer": answer, "turn_number": turn_number},
    )


def assert_state(engine, interview, answers, *, completed=False):
    with Session(engine) as db:
        session = db.get(InterviewSession, interview[1])
        turns = db.scalars(select(ConversationTurn).order_by(ConversationTurn.turn_number))
        saved_answers = [(turn.turn_number, turn.exchange_json["candidate_answer"]) for turn in turns]
        assert saved_answers == list(enumerate(answers, start=1))
        assert session.status == (InterviewStatus.COMPLETED if completed else InterviewStatus.IN_PROGRESS)
        assert (session.completed_at is not None) == completed
        assert (session.report is not None) == completed


def test_all_models_fail_then_retry_and_replay_same_question(postgres, interview, gemini, monkeypatch):
    original_generate = gemini.side_effect
    gemini.side_effect = errors.ServerError(503, {"error": {"status": "UNAVAILABLE"}}, None)
    monkeypatch.setattr(llm.time, "sleep", lambda _: None)
    monkeypatch.setattr(settings, "gemini_model", "test-primary")
    monkeypatch.setattr(settings, "gemini_fallback_models", ["test-fallback-1", "test-fallback-2"])

    failure = submit(interview, 1)
    assert failure.status_code == 503
    assert failure.json()["detail"]["code"] == "ai_unavailable"
    assert [call.kwargs["model"] for call in gemini.call_args_list] == [
        model for model in llm._build_model_sequence() for _ in range(llm.MAX_RETRIES)
    ]
    assert all("Question 1:" in call.kwargs["user_prompt"] for call in gemini.call_args_list)
    assert_state(postgres, interview, [])

    gemini.reset_mock(side_effect=True)
    gemini.side_effect = original_generate
    success = submit(interview, 1)
    assert success.status_code == 200
    assert success.json()["current_question"]["turn_number"] == 2
    assert "Question 1:" in gemini.call_args.kwargs["user_prompt"]
    assert submit(interview, 1).json() == success.json()
    assert submit(interview, 1, "A different answer.").status_code == 409
    gemini.assert_called_once()
    assert_state(postgres, interview, [ANSWER])


def test_rejects_invalid_or_future_turns(postgres, interview, gemini):
    for turn_number in (None, 0, -1, "1", True, 1.5, 3):
        assert submit(interview, turn_number).status_code == 422
    assert submit(interview, 2).status_code == 409
    assert submit(interview, 1, "  ").status_code == 422
    gemini.assert_not_called()
    assert_state(postgres, interview, [])


def test_invalid_rubric_and_application_failure_are_not_reported_as_outages(postgres, interview, gemini):
    invalid_evaluation = gemini.side_effect(response_schema=AnswerEvaluationSchema)
    invalid_evaluation.criteria[0].evidence = "Text outside the candidate's answer."
    gemini.side_effect = None
    gemini.return_value = invalid_evaluation
    invalid = submit(interview, 1)
    assert invalid.status_code == 502
    assert invalid.json()["detail"]["code"] == "invalid_evaluation"
    assert gemini.call_count == 2

    gemini.reset_mock()
    gemini.side_effect = RuntimeError("Simulated application error")
    assert submit(interview, 1).status_code == 500
    gemini.assert_called_once()
    assert_state(postgres, interview, [])


@pytest.mark.parametrize(("turn", "same_answer"), [(1, True), (1, False), (2, True), (2, False)])
def test_concurrent_answers_return_the_committed_result(postgres, interview, gemini, turn, same_answer):
    previous = []
    if turn == 2:
        assert submit(interview, 1).status_code == 200
        previous.append(ANSWER)

    race = threading.Barrier(2)
    original_generate = gemini.side_effect

    def generate(**kwargs):
        if kwargs["response_schema"] is AnswerEvaluationSchema:
            race.wait(timeout=10)
        # Two generated narratives make it possible to detect a losing result in the response.
        if kwargs["response_schema"] is InterviewReportNarrativeSchema:
            return InterviewReportNarrativeSchema(summary=str(uuid.uuid4()))
        return original_generate(**kwargs)

    gemini.side_effect = generate
    answers = [ANSWER, ANSWER if same_answer else "I used foreign keys and unique constraints."]
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(submit, interview, turn, answer) for answer in answers]
        responses = [future.result(timeout=20) for future in futures]

    assert sorted(response.status_code for response in responses) == [200, 200 if same_answer else 409]
    winner = next(i for i, response in enumerate(responses) if response.status_code == 200)
    assert_state(postgres, interview, previous + [answers[winner]], completed=turn == 2)
    if same_answer:
        assert responses[0].json() == responses[1].json()
    gemini.reset_mock()
    assert submit(interview, turn, answers[winner]).json() == responses[winner].json()
    gemini.assert_not_called()


def test_final_report_failure_preserves_previous_answers(postgres, interview, gemini, monkeypatch):
    first = submit(interview, 1)
    assert first.status_code == 200
    original_generate = gemini.side_effect

    def fail_report(**kwargs):
        if kwargs["response_schema"] is InterviewReportNarrativeSchema:
            raise errors.ServerError(503, {"error": {"status": "UNAVAILABLE"}}, None)
        return original_generate(**kwargs)

    monkeypatch.setattr(llm.time, "sleep", lambda _: None)
    gemini.side_effect = fail_report
    assert submit(interview, 2).status_code == 503
    assert_state(postgres, interview, [ANSWER])

    gemini.side_effect = original_generate
    completed = submit(interview, 2)
    assert completed.status_code == 200
    report = completed.json()["report"]
    assert report["overall_score"] == 40
    assert report["rubric_version"] == RUBRIC_VERSION
    assert report["question_count"] == 2
    assert_state(postgres, interview, [ANSWER, ANSWER], completed=True)
    gemini.reset_mock()
    assert submit(interview, 2).json() == completed.json()
    assert submit(interview, 1).json() == first.json()
    assert submit(interview, 3).status_code == 422
    gemini.assert_not_called()


def test_database_rejecting_report_rolls_back_answer_and_status(postgres, interview, gemini):
    assert submit(interview, 1).status_code == 200
    with postgres.begin() as connection:
        connection.execute(text("ALTER TABLE reports ADD CONSTRAINT reject_test_report CHECK (overall_score < 0)"))
    assert submit(interview, 2).status_code == 500
    assert_state(postgres, interview, [ANSWER])

    with postgres.begin() as connection:
        connection.execute(text("ALTER TABLE reports DROP CONSTRAINT reject_test_report"))
    assert submit(interview, 2).status_code == 200
    assert_state(postgres, interview, [ANSWER, ANSWER], completed=True)


@pytest.mark.parametrize("database_failure", [False, True])
def test_preparation_retries_same_uploads_and_replays_ready(postgres, interview, monkeypatch, database_failure):
    client, session_id, headers, _ = interview
    path = f"/api/v1/interview-sessions/{session_id}/start"
    with Session(postgres) as db:
        session = db.get(InterviewSession, session_id)
        session.status = InterviewStatus.CREATED
        session.interview_blueprint = None
        session.candidate_profile = None
        session.job_profile = None
        db.commit()

    monkeypatch.setattr(interview_service, "extract_text", lambda path: path.name)
    candidate = Mock(return_value=CandidateProfileSchema())
    job = Mock(return_value=JobProfileSchema())
    monkeypatch.setattr(interview_service, "generate_candidate_profile", candidate)
    monkeypatch.setattr(interview_service, "generate_job_profile", job)
    monkeypatch.setattr(interview_service, "generate_interview_blueprint", lambda **_: Mock(model_dump=blueprint))
    if database_failure:
        with postgres.begin() as connection:
            connection.execute(text(
                "ALTER TABLE interview_blueprints ADD CONSTRAINT reject_blueprint CHECK (false)"
            ))
    else:
        job.side_effect = llm.AIServiceUnavailable("test provider down")

    assert client.post(path, headers=headers).status_code == (500 if database_failure else 503)
    with Session(postgres) as db:
        session = db.get(InterviewSession, session_id)
        assert session.status == InterviewStatus.CREATED
        assert session.candidate_profile is not None

    if database_failure:
        with postgres.begin() as connection:
            connection.execute(text("ALTER TABLE interview_blueprints DROP CONSTRAINT reject_blueprint"))

    parsing = threading.Event()
    unblock = threading.Event()

    def finish_stage(*args, **kwargs):
        parsing.set()
        assert unblock.wait(timeout=10)
        return JobProfileSchema()

    if database_failure:
        def finish_blueprint(**kwargs):
            finish_stage()
            return Mock(model_dump=blueprint)
        monkeypatch.setattr(interview_service, "generate_interview_blueprint", finish_blueprint)
    else:
        job.side_effect = finish_stage
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(client.post, path, headers=headers)
        try:
            assert parsing.wait(timeout=10)
            assert client.post(path, headers=headers).status_code == 409
        finally:
            unblock.set()
        success = pending.result(timeout=10)
    assert success.status_code == 200
    assert client.post(path, headers=headers).json() == success.json()
    with Session(postgres) as db:
        session = db.get(InterviewSession, session_id)
        assert session.status == InterviewStatus.READY
        assert session.interview_blueprint is not None
    assert candidate.call_count == 1
    assert job.call_count == (1 if database_failure else 2)
    begin_path = f"/api/v1/interview-sessions/{session_id}/begin"
    first_question = client.post(begin_path, headers=headers)
    assert first_question.status_code == 200
    assert first_question.json()["turn_number"] == 1
    assert client.post(begin_path, headers=headers).json() == first_question.json()


def test_lifecycle_endpoints_require_authentication_and_ownership(interview, gemini):
    client, session_id, _, other_headers = interview
    for route in ("start", "begin", "answer"):
        path = f"/api/v1/interview-sessions/{session_id}/{route}"
        body = {"turn_number": 1, "answer": ANSWER}
        assert client.post(path, json=body).status_code == 401
        assert client.post(path, json=body, headers=other_headers).status_code == 404
    gemini.assert_not_called()


def test_stale_preparation_can_be_reclaimed_without_late_writes(postgres, interview, monkeypatch):
    client, session_id, headers, _ = interview
    path = f"/api/v1/interview-sessions/{session_id}/start"
    with Session(postgres) as db:
        session = db.get(InterviewSession, session_id)
        session.status = InterviewStatus.CREATED
        session.interview_blueprint = None
        session.job_profile = None
        session.candidate_profile = None
        db.commit()

    waiting = threading.Event()
    resume = threading.Event()

    def job(_text):
        if not waiting.is_set():
            waiting.set()
            assert resume.wait(timeout=10)
        return JobProfileSchema()

    monkeypatch.setattr(interview_service, "extract_text", lambda path: path.name)
    monkeypatch.setattr(interview_service, "generate_candidate_profile", lambda _: CandidateProfileSchema())
    monkeypatch.setattr(interview_service, "generate_job_profile", job)
    generate = Mock(return_value=Mock(model_dump=blueprint))
    monkeypatch.setattr(interview_service, "generate_interview_blueprint", generate)
    with ThreadPoolExecutor(max_workers=1) as pool:
        old = pool.submit(client.post, path, headers=headers)
        try:
            assert waiting.wait(timeout=5)
            assert client.post(path, headers=headers).status_code == 409
            with postgres.begin() as connection:
                connection.execute(text(
                    "UPDATE interview_sessions SET updated_at = now() - interval '7 minutes' WHERE id = :id"
                ), {"id": session_id})
            assert client.post(path, headers=headers).status_code == 200
        finally:
            resume.set()
        assert old.result(timeout=5).status_code == 409
    generate.assert_called_once()
    with Session(postgres) as db:
        assert db.get(InterviewSession, session_id).status == InterviewStatus.READY


def test_pdf_preparation_with_provider_timeout(postgres, interview, tmp_path, monkeypatch):
    import json
    import fitz
    import httpx
    from app.ai import providers
    from app.core.interview_design import SECTION_WEIGHTS

    client, session_id, headers, _ = interview
    monkeypatch.setattr(settings, "ai_provider", "groq")
    monkeypatch.setattr(settings, "groq_api_key", "test")
    monkeypatch.setattr(settings, "cloudflare_fallback_enabled", True)
    monkeypatch.setattr(settings, "cloudflare_account_id", "a" * 32)
    monkeypatch.setattr(settings, "cloudflare_api_token", "test")
    monkeypatch.setattr(providers, "_failures", {})
    with Session(postgres) as db:
        session = db.get(InterviewSession, session_id)
        session.status = InterviewStatus.CREATED
        session.interview_blueprint = session.job_profile = session.candidate_profile = None
        for row, content in [(session.resume, "Python student"), (session.job_description, "API intern")]:
            row.storage_path = str(tmp_path / row.original_filename)
            with fitz.open() as pdf:
                pdf.new_page().insert_text((50, 60), content)
                pdf.save(row.storage_path)
        db.commit()

    question = blueprint()["sections"][0]["questions"][0]
    plan = dict(duration_minutes=10, difficulty="MEDIUM", interview_instructions="Answer clearly.",
                sections=[dict(category=k, title=k, objective="Evaluate", weight=w, questions=[
                    dict(question, max_score=10, question=f"Discuss database integrity for {k}.")
                ]) for k, w in SECTION_WEIGHTS.items()])

    def reply(data):
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(data)}}]})

    post = Mock(side_effect=[reply({"summary": "Python student"}), httpx.ReadTimeout("slow"),
                             reply({"role": "API intern"}), reply(plan)])
    monkeypatch.setattr(providers.httpx, "post", post)
    result = client.post(f"/api/v1/interview-sessions/{session_id}/start", headers=headers)
    assert result.status_code == 200, result.text
    assert post.call_count == 4
    assert "api.cloudflare.com" in post.call_args_list[2].args[0]
    assert "API intern" in post.call_args_list[2].kwargs["json"]["messages"][1]["content"]
    with Session(postgres) as db:
        session = db.get(InterviewSession, session_id)
        assert session.status == InterviewStatus.READY
        assert session.interview_blueprint.model_used == "groq:" + settings.groq_model


def test_groq_repair_advances_once_and_replays(postgres, interview, monkeypatch):
    import json
    import httpx
    from app.ai import providers

    monkeypatch.setattr(settings, "ai_provider", "groq")
    monkeypatch.setattr(settings, "groq_api_key", "test")
    monkeypatch.setattr(settings, "cloudflare_fallback_enabled", False)
    monkeypatch.setattr(providers, "_failures", {})

    def reply(evidence):
        evaluation = {
            "criteria": [{"criterion_id": key, "awarded_score": 1, "evidence": evidence}
                         for key in RUBRIC_MAX_SCORES],
            "feedback": "Relevant answer.",
            "suggested_improvement": "Add an example.",
        }
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(evaluation)}}]})

    post = Mock(side_effect=[reply("Invented quote"), reply("E1")])
    monkeypatch.setattr(providers.httpx, "post", post)
    success = submit(interview, 1)
    assert success.status_code == 200
    assert success.json()["current_question"]["turn_number"] == 2
    assert submit(interview, 1).json() == success.json()
    assert post.call_count == 2
    assert_state(postgres, interview, [ANSWER])
