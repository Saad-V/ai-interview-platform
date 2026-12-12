"""Bounded connections to Sarvam speech endpoints for a verified interview turn."""

import base64
import json
import math
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from time import monotonic
from urllib.parse import urlencode

import httpx
from fastapi import HTTPException
from sqlalchemy import select, update
from websockets.asyncio.client import connect

from app.core.config import settings
from app.core.enums import InterviewStatus
from app.db.session import session_local
from app.models.interview_event import InterviewSpeechLease
from app.models.interview_session import InterviewSession
from app.services.interview_events import record_interview_event
from app.services.interview_runtime.state import elapsed_seconds
from app.services.organization_access import interview_visible_to
from app.services.usage_meter import UsageScope, record_metered_usage, session_scope, track_usage

STT_MODEL = "saaras:v4"
SAMPLE_RATE = 16_000
PCM_BYTES_PER_SECOND = SAMPLE_RATE * 2
MAX_FRAME_BYTES = 8000


@dataclass(frozen=True)
class VoiceLease:
    token: uuid.UUID
    session_id: uuid.UUID
    version: int
    scope: UsageScope
    text: str
    seconds: int


def take_lease(session_id: uuid.UUID, user_id: uuid.UUID, version: int, channel: str) -> VoiceLease:
    now = datetime.now(timezone.utc)
    with session_local.begin() as db:
        interview = db.scalar(select(InterviewSession).where(
            InterviewSession.id == session_id, interview_visible_to(user_id),
        ).with_for_update())
        if interview is None:
            raise HTTPException(404, "Interview session not found.")
        state = interview.runtime_state_json or {}
        question = state.get("current_question") or {}
        if interview.status != InterviewStatus.IN_PROGRESS or interview.runtime_version != version or not question:
            raise HTTPException(409, "This interview question is no longer active.")
        remaining = interview.planned_duration_minutes * 60 - elapsed_seconds(state)
        if remaining <= 0:
            raise HTTPException(409, "Interview time has expired.")
        row = db.scalar(select(InterviewSpeechLease).where(
            InterviewSpeechLease.interview_session_id == session_id,
            InterviewSpeechLease.channel == channel,
        ))
        seconds = min(settings.sarvam_speech_segment_seconds if channel == "stt" else 25, remaining)
        lease = VoiceLease(
            uuid.uuid4(), session_id, version, session_scope(db, interview, f"speech_{channel}"),
            " ".join(part for part in (question.get("interviewer_message"), question["question"]) if part), seconds,
        )
        if row:
            expires = row.expires_at
            if expires.tzinfo is None:
                expires = expires.replace(tzinfo=timezone.utc)
            if expires > now:
                raise HTTPException(409, "A speech connection is already active.")
            starts = row.starts + 1 if row.runtime_version == version else 1
            if starts > (6 if channel == "stt" else 2):
                raise HTTPException(429, "The managed speech limit for this question was reached.")
            row.owner_token, row.runtime_version, row.starts = lease.token, version, starts
            row.expires_at = now + timedelta(seconds=seconds + 15)
        else:
            db.add(InterviewSpeechLease(
                interview_session_id=session_id, channel=channel, owner_token=lease.token, runtime_version=version,
                starts=1, expires_at=now + timedelta(seconds=seconds + 15),
            ))
    return lease


def finalize_speech(
    lease: VoiceLease, channel: str, model: str, quantities: dict[str, int | float],
    outcome: str, metrics: dict, request_id: str | None = None, *, confirmed: bool = True,
):
    try:
        with track_usage(lease.scope):
            record_metered_usage(model, quantities, outcome, request_id, confirmed=confirmed)
        record_interview_event(lease.session_id, lease.version, f"speech.{channel}", outcome=outcome, **metrics)
    finally:
        with session_local.begin() as db:
            db.execute(update(InterviewSpeechLease).where(
                InterviewSpeechLease.interview_session_id == lease.session_id,
                InterviewSpeechLease.channel == channel,
                InterviewSpeechLease.owner_token == lease.token,
            ).values(expires_at=datetime.now(timezone.utc)))


def connect_transcriber(language: str):
    options = urlencode({
        "model": STT_MODEL, "language_code": language, "sample_rate": SAMPLE_RATE, "encoding": "linear16",
        "stream_type": "fast", "mode": "transcribe" if language == "en-IN" else "codemix",
        "endpointing": "vad", "silence_duration_ms": 850,
        "return_timestamps": "true",
    })
    return connect(
        f"wss://api.sarvam.ai/speech-to-text-realtime/ws?{options}",
        additional_headers={"api-subscription-key": settings.sarvam_api_key},
        open_timeout=6, close_timeout=2, max_size=256_000, proxy=None,
    )


def is_voice_current(lease: VoiceLease) -> bool:
    with session_local() as db:
        return db.scalar(select(InterviewSession.id).where(
            InterviewSession.id == lease.session_id,
            InterviewSession.status == InterviewStatus.IN_PROGRESS,
            InterviewSession.runtime_version == lease.version,
            interview_visible_to(lease.scope.student_id),
        )) is not None


async def send_pcm(provider, frame: bytes):
    await provider.send(json.dumps({"event": "audio_input", "audio": base64.b64encode(frame).decode("ascii")}))


def billed_seconds(message: dict) -> int | float | None:
    value = message.get("audio_duration_s")
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and 0 <= value <= 600:
        return value
    return None


def synthesizer_payload(lease: VoiceLease, language: str):
    speaker = settings.sarvam_tts_speaker or ("shubh_enhi_ads" if settings.sarvam_tts_model == "bulbul:v4-flash" else "shubh")
    return {
        "text": lease.text[:3500], "model": settings.sarvam_tts_model, "speaker": speaker,
        "language_code": "hi-IN" if language == "hi-IN" else "en-IN",
        "speech_sample_rate": SAMPLE_RATE, "output_audio_codec": "linear16", "enable_cached_responses": True,
    }


def connect_synthesizer():
    return httpx.AsyncClient(timeout=httpx.Timeout(15, connect=5))
