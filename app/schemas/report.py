import uuid

from pydantic import AliasChoices, BaseModel, ConfigDict, Field


class ReportCreate(BaseModel):
    interview_session_id: uuid.UUID
    overall_score: float | None = None
    report_json: dict
    pdf_storage_path: str | None = None

    model_config = ConfigDict(from_attributes=True)


class EvidenceSpan(BaseModel):
    start: int
    end: int
    quote: str


class ReportFinding(BaseModel):
    turn_id: uuid.UUID
    turn_number: int
    question: str
    criterion_id: str
    criterion: str
    kind: str
    awarded_score: int
    maximum_score: int
    spans: list[EvidenceSpan]
    practice: str
    observation: str | None = None
    why_it_matters: str | None = None


class QuestionFeedback(BaseModel):
    turn_number: int
    question: str
    judgments: list[ReportFinding]


class EvidenceCoverage(BaseModel):
    verified: int
    total: int


class InterviewReportResponse(BaseModel):
    findings: list[ReportFinding] = Field(default_factory=list)
    question_feedback: list[QuestionFeedback] = Field(default_factory=list)
    evidence_coverage: EvidenceCoverage | None = None
    rubric_version: str | None = None
    overall_score: float | None = Field(
        default=None,
        validation_alias=AliasChoices("overall_score", "overall_percentage")
    )
    technical_score: float | None = Field(
        default=None,
        validation_alias=AliasChoices("technical_score", "technical_percentage")
    )
    communication_score: float | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "communication_score",
            "communication_percentage",
        )
    )
    strengths: list[str] = Field(default_factory=list)
    areas_for_improvement: list[str] = Field(
        default_factory=list,
        validation_alias=AliasChoices(
            "areas_for_improvement",
            "improvements",
            "weaknesses",
        ),
    )
    summary: str = Field(
        default="",
        validation_alias=AliasChoices("summary", "overall_summary"),
    )
    recommendation: str = Field(
        default="",
        validation_alias=AliasChoices("recommendation", "hiring_recommendation"),
    )
    report_status: str = "COMPLETED"
    evaluation_status: str = "PENDING"
    evaluated_answer_count: int | None = None
    failed_answer_count: int | None = None
    unverified_evidence_count: int | None = None
    total_awarded_score: int | None = None
    total_maximum_score: int | None = None
    question_count: int | None = None
