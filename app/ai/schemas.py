import uuid
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, model_validator

from app.core.enums import InterviewDifficulty
from app.core.interview_design import (
    INTERVIEW_DESIGN_VERSION,
    QUESTION_MAX_SCORE,
    RUBRIC_MAX_SCORES,
    RUBRIC_VERSION,
    SECTION_WEIGHTS,
    InterviewSectionCategory,
    RubricCriterionId,
    question_count_for_duration,
    section_question_counts,
)


# ----------------------------
# Candidate Profile
# ----------------------------

class Education(BaseModel):
    degree: str | None = None
    specialization: str | None = None
    institution: str | None = None
    cgpa: float | None = None


class Project(BaseModel):
    name: str
    description: str
    technologies: list[str] = Field(default_factory=list)


class CandidateProfileSchema(BaseModel):
    summary: str = ""
    education: Education = Field(default_factory=Education)
    skills: list[str] = Field(default_factory=list)
    projects: list[Project] = Field(default_factory=list)
    experience: list[str] = Field(default_factory=list)
    certifications: list[str] = Field(default_factory=list)


# ----------------------------
# Job Profile
# ----------------------------

class JobProfileSchema(BaseModel):
    role: str = ""
    summary: str = ""
    required_skills: list[str] = Field(default_factory=list)
    preferred_skills: list[str] = Field(default_factory=list)
    responsibilities: list[str] = Field(default_factory=list)
    education_requirement: str | None = None
    experience_requirement: str | None = None


# ----------------------------
# Interview Blueprint
# ----------------------------

class EvaluationPointSchema(BaseModel):
    criterion_id: RubricCriterionId
    criterion: str = Field(min_length=3)
    description: str = Field(min_length=10)
    max_score: int

    @model_validator(mode="after")
    def validate_score_limit(self):
        expected = RUBRIC_MAX_SCORES[self.criterion_id.value]
        if self.max_score != expected:
            raise ValueError(
                f"{self.criterion_id.value} must be worth exactly {expected} points."
            )
        return self


class InterviewQuestionSchema(BaseModel):
    question: str = Field(min_length=10)
    difficulty: InterviewDifficulty
    expected_topics: list[str] = Field(min_length=1)
    follow_up_questions: list[str] = Field(default_factory=list)
    max_score: int = Field(ge=QUESTION_MAX_SCORE, le=QUESTION_MAX_SCORE)
    evaluation_points: list[EvaluationPointSchema] = Field(min_length=4, max_length=4)

    @model_validator(mode="before")
    @classmethod
    def complete_backend_owned_rubric(cls, values):
        """Fill omitted rubric rows from backend-owned scoring invariants.

        The model may tailor criterion descriptions, but it does not own the
        criterion set or point allocation. Missing rows are deterministically
        completed so one omission does not invalidate an entire interview.
        Duplicate rows are discarded after their first occurrence, while
        unknown criterion IDs remain validation errors.
        """
        if not isinstance(values, dict):
            return values

        normalized = dict(values)
        raw_points = normalized.get("evaluation_points") or []
        if not isinstance(raw_points, list):
            return values

        question_text = str(normalized.get("question") or "the question")
        raw_topics = normalized.get("expected_topics") or []
        topics = [str(topic).strip() for topic in raw_topics if str(topic).strip()]
        topic_summary = ", ".join(topics[:4]) or question_text

        def fallback_description(criterion_id: str) -> str:
            descriptions = {
                "ACCURACY": (
                    f"Assess technical correctness when explaining: {question_text}"
                ),
                "COVERAGE": (
                    f"Assess whether the answer addresses these expected topics: {topic_summary}."
                ),
                "REASONING": (
                    f"Assess the logic and justification used to answer: {question_text}"
                ),
                "COMMUNICATION": (
                    f"Assess clarity, structure, and directness when answering: {question_text}"
                ),
            }
            return descriptions[criterion_id]

        seen: set[str] = set()
        completed_points = []
        for raw_point in raw_points:
            if not isinstance(raw_point, dict):
                completed_points.append(raw_point)
                continue

            point = dict(raw_point)
            raw_id = point.get("criterion_id")
            criterion_id = raw_id.value if isinstance(raw_id, RubricCriterionId) else raw_id
            criterion_id = criterion_id.strip().upper() if isinstance(criterion_id, str) else criterion_id
            if criterion_id not in RUBRIC_MAX_SCORES:
                # Preserve it so Pydantic rejects unknown criterion IDs.
                completed_points.append(point)
                continue

            criterion_id = str(criterion_id)
            if criterion_id in seen:
                continue
            seen.add(criterion_id)
            point["criterion_id"] = criterion_id
            point["criterion"] = criterion_id.title()
            # Criterion weights are owned by the application, never the LLM.
            point["max_score"] = RUBRIC_MAX_SCORES[criterion_id]
            description = point.get("description")
            if not isinstance(description, str) or len(description.strip()) < 10:
                point["description"] = fallback_description(criterion_id)
            completed_points.append(point)

        for criterion_id, maximum_score in RUBRIC_MAX_SCORES.items():
            if criterion_id in seen:
                continue
            completed_points.append(
                {
                    "criterion_id": criterion_id,
                    "criterion": criterion_id.title(),
                    "description": fallback_description(criterion_id),
                    "max_score": maximum_score,
                }
            )

        normalized["evaluation_points"] = completed_points
        return normalized

    @model_validator(mode="after")
    def validate_rubric(self):
        if self.max_score != QUESTION_MAX_SCORE:
            raise ValueError(f"Every question must be worth {QUESTION_MAX_SCORE} points.")
        expected = set(RubricCriterionId)
        actual = {point.criterion_id for point in self.evaluation_points}
        if len(self.evaluation_points) != len(expected) or actual != expected:
            raise ValueError("Every question must define each rubric criterion exactly once.")
        return self


class GeneratedInterviewSectionSchema(BaseModel):
    category: InterviewSectionCategory
    title: str
    objective: str
    questions: list[InterviewQuestionSchema] = Field(default_factory=list)


class InterviewSectionSchema(GeneratedInterviewSectionSchema):
    weight: int


class InterviewBlueprintFields(BaseModel):
    design_version: str = INTERVIEW_DESIGN_VERSION
    rubric_version: str = RUBRIC_VERSION
    duration_minutes: int
    difficulty: InterviewDifficulty
    overall_focus: list[str] = Field(default_factory=list)
    interview_instructions: str


class GeneratedInterviewBlueprintSchema(InterviewBlueprintFields):
    sections: list[GeneratedInterviewSectionSchema] = Field(default_factory=list)


class InterviewBlueprintSchema(InterviewBlueprintFields):
    sections: list[InterviewSectionSchema] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_design(self):
        if self.design_version != INTERVIEW_DESIGN_VERSION:
            raise ValueError("Interview blueprint uses an unsupported design version.")
        if self.rubric_version != RUBRIC_VERSION:
            raise ValueError("Interview blueprint uses an unsupported scoring rubric.")

        expected_counts = section_question_counts(
            question_count_for_duration(self.duration_minutes)
        )
        sections = {section.category.value: section for section in self.sections}
        if set(sections) != set(expected_counts):
            raise ValueError("Blueprint must contain each required interview section exactly once.")
        if [section.category.value for section in self.sections] != list(SECTION_WEIGHTS):
            raise ValueError("Interview sections must be returned in the required order.")

        seen_questions = set()
        for category, expected_count in expected_counts.items():
            section = sections[category]
            if len(section.questions) != expected_count:
                raise ValueError(
                    f"{category} must contain exactly {expected_count} questions."
                )
            if section.weight != SECTION_WEIGHTS[category]:
                raise ValueError(f"{category} has an invalid section weight.")
            if any(question.difficulty != self.difficulty for question in section.questions):
                raise ValueError("Every question must match the selected interview difficulty.")
            for question in section.questions:
                normalized_question = " ".join(question.question.casefold().split())
                if normalized_question in seen_questions:
                    raise ValueError("Interview blueprint contains duplicate questions.")
                seen_questions.add(normalized_question)
        return self


class LiveInterviewDecisionSchema(BaseModel):
    """Bounded action returned by the live interviewer model."""

    action: Literal["PROBE", "CLARIFY", "ADVANCE", "END"]
    reason: str = Field(default="", max_length=300)
    follow_up_question: str | None = Field(default=None, max_length=600)
    interviewer_message: str = Field(default="", max_length=160)
    covered_topics: list[str] = Field(default_factory=list, max_length=8)
    missing_topics: list[str] = Field(default_factory=list, max_length=8)
    candidate_requested_stop: bool = False

    @model_validator(mode="after")
    def validate_action_payload(self):
        if self.action in {"PROBE", "CLARIFY"}:
            if not self.follow_up_question or len(self.follow_up_question.strip()) < 10:
                raise ValueError("PROBE and CLARIFY require one substantive follow-up question.")
        elif self.follow_up_question is not None:
            self.follow_up_question = None
        return self


class InterviewReportNarrativeSchema(BaseModel):
    strengths: list[str] = Field(default_factory=list, max_length=6)
    areas_for_improvement: list[str] = Field(default_factory=list, max_length=6)
    summary: str = Field(min_length=60, max_length=2400)

    @model_validator(mode="after")
    def validate_report_content(self):
        self.strengths = [item.strip() for item in self.strengths if item.strip()]
        self.areas_for_improvement = [
            item.strip() for item in self.areas_for_improvement if item.strip()
        ]
        if not self.strengths:
            raise ValueError("A qualitative report must contain at least one strength or evidence limitation.")
        if not self.areas_for_improvement:
            raise ValueError("A qualitative report must contain at least one actionable improvement area.")
        if len(self.summary.strip()) < 60:
            raise ValueError("A qualitative report summary must contain at least 60 characters.")
        return self


ShortEvaluationText = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=180),
]


class CriterionEvaluationSchema(BaseModel):
    criterion_id: RubricCriterionId
    awarded_score: int = Field(ge=0, le=max(RUBRIC_MAX_SCORES.values()))
    evidence: str = Field(min_length=1, max_length=240)


class AnswerEvaluationSchema(BaseModel):
    # Exactly four concise rubric rows are required; the backend owns totals.
    criteria: list[CriterionEvaluationSchema] = Field(min_length=4, max_length=4)
    feedback: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=320)]
    strengths: list[ShortEvaluationText] = Field(default_factory=list, max_length=2)
    weaknesses: list[ShortEvaluationText] = Field(default_factory=list, max_length=2)
    missing_topics: list[ShortEvaluationText] = Field(default_factory=list, max_length=3)
    suggested_improvement: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=240),
    ]

    @model_validator(mode="after")
    def validate_criterion_set(self):
        criterion_ids = [item.criterion_id for item in self.criteria]
        if len(set(criterion_ids)) != len(RUBRIC_MAX_SCORES):
            raise ValueError("Answer evaluation must contain each rubric criterion exactly once.")
        if set(criterion_ids) != set(RubricCriterionId):
            raise ValueError("Answer evaluation contains a missing or unexpected rubric criterion.")
        return self
