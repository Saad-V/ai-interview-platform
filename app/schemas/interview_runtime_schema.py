from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints

from app.schemas.report import InterviewReportResponse

class QuestionResponse(BaseModel):
    turn_number: int
    section_title: str
    question: str

class SubmitAnswerRequest(BaseModel):
    turn_number: int = Field(gt=0, strict=True)
    answer: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]

class SubmitAnswerResponse(BaseModel):
    interview_completed: bool

    current_question: QuestionResponse | None = None

    report: InterviewReportResponse | None = None
