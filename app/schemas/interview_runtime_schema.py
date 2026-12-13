import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.schemas.report import InterviewReportResponse


class QuestionResponse(BaseModel):
    turn_number: int
    section_title: str
    question: str
    question_type: Literal["MAIN", "FOLLOW_UP"] = "MAIN"
    main_question_number: int = 1
    main_questions_completed: int = 0
    total_main_questions: int = 1
    action: Literal["START", "PROBE", "CLARIFY", "ADVANCE"] = "START"
    interviewer_message: str = ""
    question_id: str = ""
    runtime_version: int = 0
    deadline_at: datetime | None = None
    managed_speech: bool = False
    managed_tts: bool = False
    sections: list[tuple[str, int, int]] = Field(default_factory=list)
    section_category: str | None = None


class VoiceMetrics(BaseModel):
    first_partial_ms: int | None = Field(default=None, ge=0, le=180_000)
    first_final_ms: int | None = Field(default=None, ge=0, le=180_000)
    first_audible_ms: int | None = Field(default=None, ge=0, le=180_000)
    turn_to_audio_ms: int | None = Field(default=None, ge=0, le=180_000)


class SubmitAnswerRequest(BaseModel):
    answer: str = Field(min_length=1, max_length=8000)
    submission_id: uuid.UUID | None = None
    question_id: str | None = Field(default=None, min_length=1, max_length=128)
    runtime_version: int | None = Field(default=None, ge=0)
    input_mode: Literal["typed", "browser", "sarvam"] = "typed"
    voice_metrics: VoiceMetrics | None = None

    @model_validator(mode="after")
    def require_complete_identity(self):
        parts = (self.submission_id, self.question_id, self.runtime_version)
        if any(value is not None for value in parts) and any(value is None for value in parts):
            raise ValueError("Submission ID, question ID and runtime version are required together.")
        return self


class SubmitAnswerResponse(BaseModel):
    interview_completed: bool
    current_question: QuestionResponse | None = None
    report: InterviewReportResponse | None = None
    action: Literal["PROBE", "CLARIFY", "ADVANCE", "END"] | None = None
