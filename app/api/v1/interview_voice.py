import asyncio
import json
import uuid
from time import monotonic
from typing import Literal

import anyio
import httpx
import jwt
from fastapi import APIRouter, Depends, Header, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, ValidationError
from starlette.concurrency import run_in_threadpool
from websockets.exceptions import WebSocketException

from app.api.dependencies import require_playable_interview
from app.core.config import settings
from app.core.enums import InterviewStatus
from app.core.security import create_speech_ticket, decode_speech_ticket
from app.models.interview_session import InterviewSession
from app.services import speech

router = APIRouter(prefix="/interview-sessions", tags=["Interview voice"])


class VoiceRequest(BaseModel):
    runtime_version: int = Field(ge=0)
    language: Literal["auto", "en-IN", "hi-IN"] = "auto"


class VoiceHello(BaseModel):
    ticket: str = Field(min_length=16, max_length=1200)
    language: Literal["auto", "en-IN", "hi-IN"] = "auto"


def check_enabled():
    if not settings.sarvam_speech_enabled or not settings.sarvam_api_key:
        raise HTTPException(503, "Managed speech is unavailable. Use browser voice.")


@router.post("/{session_id}/voice-ticket")
def issue_voice_ticket(
    payload: VoiceRequest,
    interview: InterviewSession = Depends(require_playable_interview),
    origin: str | None = Header(default=None),
):
    check_enabled()
    if origin is not None and origin not in settings.parsed_cors_allowed_origins:
        raise HTTPException(403, "Voice access is blocked for this site. Open the original interview link or contact support.")
    if interview.status != InterviewStatus.IN_PROGRESS or interview.runtime_version != payload.runtime_version:
        raise HTTPException(409, "Reconnect to continue from the current question.")
    return {"ticket": create_speech_ticket(str(interview.user_id), str(interview.id), interview.runtime_version)}


@router.websocket("/{session_id}/speech")
async def transcribe(session_id: uuid.UUID, client: WebSocket):
    if client.headers.get("origin") not in settings.parsed_cors_allowed_origins:
        await client.close(code=1008)
        return
    if not settings.sarvam_speech_enabled or not settings.sarvam_api_key:
        await client.close(code=1008)
        return
    await client.accept()
    try:
        raw = await asyncio.wait_for(client.receive_text(), timeout=5)
        if len(raw) > 1400:
            raise ValueError
        hello = VoiceHello.model_validate_json(raw)
        claims = decode_speech_ticket(hello.ticket, str(session_id))
        lease = await run_in_threadpool(speech.take_lease, session_id, uuid.UUID(claims["sub"]), claims["version"], "stt")
    except (ValidationError, jwt.InvalidTokenError, ValueError, TypeError, RuntimeError, TimeoutError, HTTPException, WebSocketDisconnect):
        await close_client(client, 1008)
        return

    started = monotonic()
    first_frame = None
    first_partial = None
    first_final = None
    bytes_sent = 0
    duration = None
    request_id = None
    disconnected = False
    last_speech_end = None
    final_after_speech_ms = None
    voiced_segments = 0
    outcome = "interrupted"
    tasks = []

    async def forward_audio(provider):
        nonlocal bytes_sent, first_frame, disconnected
        next_check = started + 5
        while True:
            message = await client.receive()
            if message["type"] == "websocket.disconnect":
                disconnected = True
                await provider.send('{"event":"end"}')
                return
            frame = message.get("bytes")
            if frame is not None:
                if monotonic() >= next_check:
                    if not await run_in_threadpool(speech.is_voice_current, lease):
                        await provider.send('{"event":"end"}')
                        return
                    next_check = monotonic() + 5
                if not frame or len(frame) > speech.MAX_FRAME_BYTES or len(frame) % 2:
                    raise ValueError("Invalid PCM frame.")
                if bytes_sent + len(frame) > min(
                    speech.PCM_BYTES_PER_SECOND * lease.seconds,
                    speech.PCM_BYTES_PER_SECOND * (max(0, monotonic() - started) + 2),
                ):
                    await provider.send('{"event":"end"}')
                    return
                await speech.send_pcm(provider, frame)
                bytes_sent += len(frame)
                first_frame = first_frame or monotonic()
            elif message.get("text") == "end":
                await provider.send('{"event":"end"}')
                return
            else:
                raise ValueError("Invalid speech control message.")

    async def forward_transcript(provider):
        nonlocal first_partial, first_final, duration, request_id, outcome, last_speech_end, voiced_segments, final_after_speech_ms
        async for raw_event in provider:
            event = json.loads(raw_event)
            kind = event.get("event")
            if kind == "session.begin":
                request_id = event.get("request_id") or event.get("session_id")
                await client.send_json({"type": "ready"})
            elif kind == "vad.speech_start":
                last_speech_end = None
                if not disconnected:
                    await client.send_json({"type": "speech_start"})
            elif kind == "vad.speech_end":
                voiced_segments += 1
                last_speech_end = monotonic()
                if not disconnected:
                    await client.send_json({"type": "speech_end"})
            elif kind in {"transcript.partial", "transcript.final"}:
                final = kind == "transcript.final"
                if final:
                    first_final = first_final or monotonic()
                    if last_speech_end is not None and final_after_speech_ms is None:
                        final_after_speech_ms = round((monotonic() - last_speech_end) * 1000)
                else:
                    first_partial = first_partial or monotonic()
                if not disconnected:
                    await client.send_json({
                        "type": "final" if final else "partial",
                        "text": str(event.get("text") or "")[:8000],
                    })
            elif kind == "session.end":
                duration = speech.billed_seconds(event)
                outcome = "completed"
                return
            elif kind == "error" and event.get("is_fatal", True):
                raise ValueError("Transcription provider stopped the stream.")

    try:
        async with asyncio.timeout(lease.seconds + 9):
            async with speech.connect_transcriber(hello.language) as provider:
                upload = asyncio.create_task(forward_audio(provider))
                download = asyncio.create_task(forward_transcript(provider))
                tasks = [upload, download]
                try:
                    done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                    for task in done:
                        task.result()
                    if upload in done and not download.done():
                        await asyncio.wait_for(download, timeout=5)
                finally:
                    for task in tasks:
                        if not task.done():
                            task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
    except (TimeoutError, WebSocketException, WebSocketDisconnect, OSError, RuntimeError, ValueError, AttributeError, TypeError):
        if not disconnected:
            try:
                await client.send_json({"type": "error", "message": "Managed transcription stopped. Your draft is preserved."})
            except (RuntimeError, WebSocketDisconnect):
                pass
    finally:
        estimate = (bytes_sent + speech.PCM_BYTES_PER_SECOND - 1) // speech.PCM_BYTES_PER_SECOND
        with anyio.CancelScope(shield=True):
            await run_in_threadpool(
                speech.finalize_speech, lease, "stt", speech.STT_MODEL,
                {"stt_seconds": duration if duration is not None else estimate}, outcome,
                {
                    "first_partial_ms": max(0, round((first_partial - first_frame) * 1000)) if first_partial and first_frame else None,
                    "first_final_ms": max(0, round((first_final - first_frame) * 1000)) if first_final and first_frame else None,
                    "provider_duration_reported": duration is not None, "language": hello.language,
                    "voiced_segments": voiced_segments,
                    "final_after_speech_ms": final_after_speech_ms,
                },
                request_id if isinstance(request_id, str) else None, confirmed=duration is not None or bytes_sent == 0,
            )
        if not disconnected:
            try:
                if outcome == "completed":
                    await client.send_json({"type": "ended"})
            except (RuntimeError, WebSocketDisconnect):
                pass
            await close_client(client)


async def close_client(client: WebSocket, code: int = 1000):
    try:
        await client.close(code=code)
    except (RuntimeError, WebSocketDisconnect):
        pass


@router.post("/{session_id}/speak")
def speak(payload: VoiceRequest, interview: InterviewSession = Depends(require_playable_interview)):
    if not settings.inworld_api_key:
        raise HTTPException(503, "Inworld speech is unavailable. Use browser voice.")
    lease = speech.take_lease(interview.id, interview.user_id, payload.runtime_version, "tts")
    request_body = speech.synthesizer_payload(lease)

    async def audio_stream():
        started = monotonic()
        first_audio_ms = None
        outcome, request_id = "interrupted", None
        characters = None
        accepted = False
        try:
            async with asyncio.timeout(lease.seconds):
                async with speech.connect_synthesizer() as client:
                    async with client.stream(
                        "POST", "https://api.inworld.ai/tts/v1/voice:stream", json=request_body,
                        headers={"Authorization": f"Basic {settings.inworld_api_key}"},
                    ) as upstream:
                        upstream.raise_for_status()
                        request_id = upstream.headers.get("x-request-id")
                        accepted = True
                        async for line in upstream.aiter_lines():
                            if not line.strip():
                                continue
                            chunk, count = speech.decode_synthesis_line(line)
                            if count is not None:
                                characters = (characters or 0) + count
                            if chunk:
                                if first_audio_ms is None:
                                    first_audio_ms = round((monotonic() - started) * 1000)
                                yield chunk
                        outcome = "completed" if first_audio_ms is not None else "empty"
        except (httpx.HTTPError, TimeoutError, ValueError):
            outcome = "failed"
        finally:
            # Shield cleanup so an interrupted playback still releases the lease.
            with anyio.CancelScope(shield=True):
                await run_in_threadpool(
                    speech.finalize_speech, lease, "tts", speech.TTS_MODEL,
                    {"tts_characters": characters if characters is not None else (len(request_body["text"]) if accepted else 0)},
                    outcome, {"first_audio_ms": first_audio_ms}, request_id, confirmed=characters is not None and outcome == "completed",
                )

    return StreamingResponse(audio_stream(), media_type="audio/pcm", headers={
        "Cache-Control": "private, no-store", "X-Audio-Sample-Rate": str(speech.SAMPLE_RATE), "X-Accel-Buffering": "no",
    })
