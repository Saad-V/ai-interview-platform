from typing import Literal

from pydantic import BaseModel, Field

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


class SubmitAnswerRequest(BaseModel):
    answer: str = Field(min_length=1, max_length=8000)


class SubmitAnswerResponse(BaseModel):
    interview_completed: bool
    current_question: QuestionResponse | None = None
    report: InterviewReportResponse | None = None
    action: Literal["PROBE", "CLARIFY", "ADVANCE", "END"] | None = None
