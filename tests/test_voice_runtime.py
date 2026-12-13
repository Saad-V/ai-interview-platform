import asyncio
import json
import uuid
from zipfile import ZipFile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Event

import httpx
import pytest
from fastapi import WebSocketDisconnect
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.ai.providers.errors import LLMInvalidResponseError
from app.ai.providers.sarvam import SarvamProvider
from app.ai.schemas import LiveInterviewDecisionSchema
from app.core.config import settings
from app.core.enums import InterviewStatus
from app.main import app
from app.models.commerce import ProviderUsage
from app.models.conversation_turn import ConversationTurn
from app.models.evaluation_job import EvaluationJob
from app.models.interview_blueprint import InterviewBlueprint
from app.models.interview_event import AnswerSubmission, InterviewEvent
from app.models.interview_session import InterviewSession
from app.repositories.interview_repository import InterviewRepository
from app.schemas.interview_blueprint import InterviewBlueprintCreate
from app.services import interview_service, speech
from app.workers import evaluation_worker
from test_interview_blueprint_service import _valid_blueprint_payload
from test_organization_workspaces import workspace_engine, workspaces  # noqa: F401
from test_phase3_workflows import commerce, configure_policy, make_campaign, upload_version  # noqa: F401


@pytest.fixture
def live_session(commerce, monkeypatch):
    request, ids, org, _, engine = commerce
    configure_policy(request, org, mode="payg", monthly_limit_paise=1000, hold_paise=600)
    _, invitation_token = make_campaign(request, ids, org, engine)
    resume = upload_version(request, org, "student_a", "resume.txt", b"Candidate with Python and SQL experience.")
    attempt = request("POST", "/student/invitations/start", "student_a", json={
        "token": invitation_token, "resume_version_id": resume["id"], "request_id": str(uuid.uuid4()), "consent": True,
    })
    assert attempt.status_code == 200, attempt.text
    session_id = uuid.UUID(attempt.json()["session_id"])
    with Session(engine) as db:
        db.get(InterviewSession, session_id).status = InterviewStatus.READY
        db.add(InterviewBlueprint(
            interview_session_id=session_id, blueprint_json=_valid_blueprint_payload(), model_used="fixture",
        ))
        db.commit()
    path = f"/interview-sessions/{session_id}"
    monkeypatch.setattr(settings, "inworld_api_key", "fixture-inworld")
    monkeypatch.setattr(settings, "inworld_voice_id", "Ashley")
    monkeypatch.setattr(settings, "sarvam_speech_enabled", True)
    monkeypatch.setattr(settings, "sarvam_api_key", "fixture-speech")
    monkeypatch.setattr(speech, "session_local", sessionmaker(engine))
    monkeypatch.setattr("app.db.session.session_local", sessionmaker(engine))
    question = request("POST", path + "/begin", "student_a").json()
    assert question["runtime_version"] == 0 and question["deadline_at"]
    assert question["managed_tts"]
    assert question["section_category"] == "INTRODUCTION"
    assert question["sections"] == [[category, 0, 1] for category in ("INTRODUCTION", "PROJECTS", "TECHNICAL", "BEHAVIORAL")]
    return request, engine, session_id, path, question


def test_section_progress_survives_reordered_json_keys():
    from app.services.interview_runtime.state import create_initial_runtime_state, question_response

    state = create_initial_runtime_state([{
        "question_id": "INTRODUCTION-01", "section_category": "INTRODUCTION",
        "section_title": "Introduction", "question": "Tell me about yourself.",
    }])
    state["section_totals"] = {"PROJECTS": 1, "INTRODUCTION": 1}
    state["total_main_questions"] = 2
    response = question_response(state, action="START")
    assert response.sections == [("INTRODUCTION", 0, 1), ("PROJECTS", 0, 1)]


def request_body(question, **changes):
    return {
        "answer": "I used a small unit test to verify the result.",
        "question_id": question["question_id"], "runtime_version": question["runtime_version"],
        "submission_id": str(uuid.uuid4()), "input_mode": "browser",
        "voice_metrics": {"first_partial_ms": 450}, **changes,
    }


def test_reconnect_stale_turn_and_answer_replay_are_transactional(live_session, monkeypatch):
    request, engine, session_id, path, question = live_session
    decisions = []

    def choose(context):
        decisions.append(context)
        return LiveInterviewDecisionSchema(action="ADVANCE")

    monkeypatch.setattr(interview_service, "decide_next_action", choose)
    assert request("POST", path + "/begin", "student_a").json() == question
    assert request("POST", path + "/answer", "student_b", json=request_body(question)).status_code == 404
    assert request("POST", path + "/answer", "student_a", json={"answer": "typed text"}).status_code == 422
    assert request("POST", path + "/answer", "student_a", json=request_body(question, input_mode="typed")).status_code == 422
    assert request("POST", path + "/answer", "student_a", json=request_body(question, runtime_version=3)).status_code == 409
    payload = request_body(question)
    first = request("POST", path + "/answer", "student_a", json=payload)
    assert first.status_code == 200, first.text
    assert first.json()["current_question"]["runtime_version"] == 1
    assert first.json()["current_question"]["sections"][0] == ["INTRODUCTION", 1, 1]
    assert request("POST", path + "/begin", "student_a").json() == first.json()["current_question"]
    assert request("POST", path + "/answer", "student_a", json=payload).json() == first.json()
    assert request("POST", path + "/answer", "student_a", json={**payload, "answer": "different"}).status_code == 409
    assert request("POST", path + "/finish", "student_a").status_code == 204
    assert request("POST", path + "/finish", "student_a").status_code == 204
    assert request("POST", path + "/answer", "student_a", json=payload).json() == first.json()
    assert len(decisions) == 1
    with Session(engine) as db:
        assert db.scalar(select(func.count(ConversationTurn.id))) == 1
        assert db.scalar(select(func.count(AnswerSubmission.id))) == 1
        assert db.scalar(select(func.count(EvaluationJob.id))) == 2
        event = db.scalar(select(InterviewEvent).where(InterviewEvent.kind == "answer.committed"))
        assert event.interview_session_id == session_id
        assert event.detail["voice_metrics"] == {"first_partial_ms": 450}



def test_support_issues_are_private_and_linked_to_the_interview(live_session, tmp_path, monkeypatch):
    request, _, session_id, path, _ = live_session
    monkeypatch.setattr("app.utils.file_storage.STORAGE_ROOT", tmp_path)
    assert request("POST", path + "/support", "student_b", data={"issue": "Audio unavailable."}).status_code == 404
    assert request("POST", path + "/materials", "student_a").status_code == 404
    assert request("POST", path + "/support", "student_a", data={"issue": "Audio unavailable."},
                   files={"screenshot": ("image.png", b"invalid image", "image/png")}).status_code == 422
    result = request("POST", path + "/support", "student_a", data={"issue": "Audio unavailable."},
                     files={"screenshot": ("image.png", b"\x89PNG\r\n\x1a\nimage", "image/png")})
    assert result.status_code == 201
    stored = tmp_path / "interview-room" / "support" / str(session_id) / f"{result.json()['reference']}.zip"
    with ZipFile(stored) as archive:
        assert json.loads(archive.read("submission.json"))["issue"] == "Audio unavailable."
        assert archive.read("attachment.png").endswith(b"image")


def test_pending_answer_is_not_charged_twice_under_concurrency(live_session, monkeypatch):
    request, engine, _, path, question = live_session
    if engine.dialect.name != "postgresql":
        pytest.skip("Concurrent request claim requires PostgreSQL row locks.")
    in_provider, release = Event(), Event()

    def hold(_):
        in_provider.set()
        assert release.wait(8)
        return LiveInterviewDecisionSchema(action="ADVANCE")

    monkeypatch.setattr(interview_service, "decide_next_action", hold)
    payload = request_body(question)
    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(request, "POST", path + "/answer", "student_a", json=payload)
        try:
            assert in_provider.wait(6)
            assert request("POST", path + "/answer", "student_a", json=payload).status_code == 409
        finally:
            release.set()
        assert first.result().status_code == 200
    assert request("POST", path + "/answer", "student_a", json=payload).status_code == 200


def test_stale_preparation_cannot_overwrite_recovered_plan(live_session):
    _, engine, session_id, _, _ = live_session
    old, new = uuid.uuid4(), uuid.uuid4()
    repository = InterviewRepository()
    with Session(engine) as db:
        row = db.get(InterviewSession, session_id)
        row.status = InterviewStatus.PARSING
        row.preparation_token = old
        row.preparation_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
        assert repository.claim_for_preparation(db, session_id, new)
        plan = InterviewBlueprintCreate(
            interview_session_id=session_id, blueprint_json=_valid_blueprint_payload(), model_used="verified-new",
        )
        assert not repository.complete_preparation(db, session_id, old, {}, {}, plan)
        repository.release_preparation(db, session_id, old)
        assert db.get(InterviewSession, session_id).preparation_token == new
        assert repository.complete_preparation(db, session_id, new, {"summary": "candidate"}, {"role": "engineer"}, plan)
        row = db.get(InterviewSession, session_id)
        assert row.status == InterviewStatus.READY and row.preparation_token is None
        assert row.interview_blueprint.model_used == "verified-new"
        assert row.candidate_profile.profile_json == {"summary": "candidate"}
        assert row.job_profile.profile_json == {"role": "engineer"}


def test_expired_silent_interview_abandons_without_evaluation(live_session, monkeypatch):
    _, engine, session_id, _, _ = live_session
    monkeypatch.setattr(evaluation_worker, "session_local", sessionmaker(engine))
    with Session(engine) as db:
        row = db.get(InterviewSession, session_id)
        old_start = datetime.now(timezone.utc) - timedelta(minutes=12)
        row.created_at = old_start
        row.runtime_state_json = {**row.runtime_state_json, "started_at": old_start.isoformat()}
        db.commit()
    evaluation_worker.close_expired_interviews()
    with Session(engine) as db:
        assert db.get(InterviewSession, session_id).status == InterviewStatus.FAILED
        assert db.scalar(select(func.count(EvaluationJob.id))) == 0


@pytest.mark.parametrize(("language", "partial", "final"), [
    ("en-IN", "left", "left join"),
    ("hi-IN", "मैंने SQL", "मैंने SQL में left join इस्तेमाल किया"),
])
def test_voice_ticket_stt_commit_and_tts_use_the_current_question(live_session, monkeypatch, language, partial, final):
    request, engine, session_id, path, question = live_session
    sent = []

    class Provider:
        async def __aenter__(self):
            self.queue = asyncio.Queue()
            self.queue.put_nowait(json.dumps({"event": "session.begin", "session_id": "fixture-stt"}))
            return self

        async def __aexit__(self, *args):
            pass

        async def send(self, payload):
            event = json.loads(payload)
            sent.append(event)
            if event["event"] == "audio_input":
                self.queue.put_nowait(json.dumps({"event": "vad.speech_start"}))
                self.queue.put_nowait(json.dumps({"event": "transcript.partial", "text": partial}))
            elif event["event"] == "end":
                self.queue.put_nowait(json.dumps({"event": "vad.speech_end"}))
                self.queue.put_nowait(json.dumps({"event": "transcript.final", "text": final}))
                self.queue.put_nowait(json.dumps({"event": "session.end", "audio_duration_s": 1.2}))

        def __aiter__(self):
            return self

        async def __anext__(self):
            return await self.queue.get()

    def synthesize(http_request):
        data = json.loads(http_request.content)
        assert question["question"] in data["text"]
        assert "untrusted text" not in data["text"]
        assert str(http_request.url) == "https://api.inworld.ai/tts/v1/voice:stream"
        assert http_request.headers["Authorization"] == "Basic fixture-inworld"
        assert "api-subscription-key" not in http_request.headers
        assert data["modelId"] == "inworld-tts-2-flash" and data["voiceId"] == "Ashley"
        assert data["audioConfig"] == {"audioEncoding": "PCM", "sampleRateHertz": 16000}
        return httpx.Response(200, text="\n".join(
            json.dumps({"result": {"audioContent": audio, "usage": {"processedCharactersCount": count}}})
            for audio, count in [("AAA=", 12), ("AQA=", 3)]
        ))

    monkeypatch.setattr(speech, "connect_transcriber", lambda _: Provider())
    monkeypatch.setattr(speech, "connect_synthesizer", lambda: httpx.AsyncClient(transport=httpx.MockTransport(synthesize)))
    arguments = {"runtime_version": 0, "language": language}
    assert request("POST", path + "/voice-ticket", "student_b", json=arguments).status_code == 404
    token = request("POST", path + "/voice-ticket", "student_a", json=arguments).json()["ticket"]
    client = TestClient(app)
    try:
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/api/v1" + path + "/speech", headers={"Origin": "https://disallowed.example"}):
                pytest.fail("Unauthorized origin was accepted.")
        with client.websocket_connect("/api/v1" + path + "/speech", headers={"Origin": settings.parsed_cors_allowed_origins[0]}) as socket:
            socket.send_json({"ticket": token, "language": language})
            assert socket.receive_json() == {"type": "ready"}
            socket.send_bytes(bytes(3200))
            assert socket.receive_json() == {"type": "speech_start"}
            assert socket.receive_json() == {"type": "partial", "text": partial}
            socket.send_text("end")
            assert socket.receive_json() == {"type": "speech_end"}
            assert socket.receive_json() == {"type": "final", "text": final}
            assert socket.receive_json() == {"type": "ended"}
    finally:
        client.close()
    assert [event["event"] for event in sent] == ["audio_input", "end"]
    timing = request("POST", path + "/speak", "student_a", json={**arguments, "text": "untrusted text"})
    assert timing.content == b"\x00\x00\x01\x00"
    assert timing.status_code == 200 and timing.headers["content-type"] == "audio/pcm"
    assert request("POST", path + "/speak", "student_a", json={**arguments, "runtime_version": 1}).status_code == 409
    assert request("POST", path + "/finish", "student_a").status_code == 204
    with Session(engine) as db:
        rows = {row.operation: row for row in db.scalars(select(ProviderUsage).where(ProviderUsage.session_id == session_id))}
        assert rows["speech_stt"].quantities == {"stt_seconds": 1.2}
        assert rows["speech_stt"].provider == "sarvam"
        assert rows["speech_tts"].provider == "inworld"
        assert rows["speech_tts"].quantities == {"tts_characters": 15}
        assert rows["speech_tts"].cost_nanorupees is None
        stt = db.scalar(select(InterviewEvent).where(InterviewEvent.interview_session_id == session_id, InterviewEvent.kind == "speech.stt"))
        assert stt.detail["language"] == language and stt.detail["voiced_segments"] == 1
        assert stt.detail["final_after_speech_ms"] >= 0
        assert db.get(InterviewSession, session_id).status == InterviewStatus.FAILED
        assert db.scalar(select(func.count(EvaluationJob.id))) == 0


@pytest.mark.parametrize("complete", [True, False])
def test_sarvam_v2_stream_uses_terminal_usage_and_validates_complete_json(complete):
    def provider_response(request):
        body = json.loads(request.content)
        assert body["stream"] and body["stream_options"]["include_usage"]
        fragment = ({"delta": {"content": '{"action":'}}, {"delta": {"content": '"ADVANCE"}'}, "finish_reason": "stop"})
        lines = [
            f"data: {json.dumps({'choices': [choice]})}" for choice in fragment
        ] + ['data: {"id":"v2-test","choices":[],"usage":{"prompt_tokens":10,"completion_tokens":4}}']
        if complete:
            lines.append("data: [DONE]")
        return httpx.Response(200, text="\n\n".join(lines), headers={"Content-Type": "text/event-stream"})

    model = SarvamProvider(api_key="fixture", base_url="https://api.sarvam.ai/v2", transport=httpx.MockTransport(provider_response))
    args = {
        "model": "sarvam-105b-conversations", "system_prompt": "Choose an action.", "user_prompt": "Advance.",
        "response_schema": LiveInterviewDecisionSchema, "temperature": 0.2, "stream": True,
    }
    try:
        if complete:
            assert model.generate_structured_output(**args).action == "ADVANCE"
        else:
            with pytest.raises(LLMInvalidResponseError):
                model.generate_structured_output(**args)
    finally:
        model.close()
