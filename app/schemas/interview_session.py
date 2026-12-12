from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from app.core.enums import InterviewDifficulty, InterviewStatus
import uuid
from datetime import datetime

class InterviewSessionCreate(BaseModel):
     planned_duration_minutes: int = Field(ge=10, le=120)
     difficulty: InterviewDifficulty
     organization_id: uuid.UUID | None = None

class InterviewSessionResponse(BaseModel):
    id: uuid.UUID
    status: InterviewStatus
    difficulty: InterviewDifficulty
    planned_duration_minutes: int
    created_at: datetime   
    model_config = ConfigDict(from_attributes=True)


class InterviewFeedback(BaseModel):
    rating: int | None = Field(default=None, ge=1, le=5, strict=True)
    comments: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] | None = None


class InterviewCompletion(BaseModel):
    report: Literal["none", "preparing", "ready", "failed"]
    email: Literal["pending", "sent", "failed", "unavailable"]
    feedback_submitted: bool
