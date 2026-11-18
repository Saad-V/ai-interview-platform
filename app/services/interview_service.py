import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.ai.providers.errors import (
    LLMConnectionError,
    LLMRateLimitError,
    LLMTimeoutError,
    LLMUnavailableError,
)
from app.models.interview_session import InterviewSession
from app.repositories.candidate_profile_repository import CandidateProfileRepository
from app.repositories.interview_blueprint_repository import InterviewBlueprintRepository
from app.repositories.job_profile_repository import JobProfileRepository
from app.schemas.interview_blueprint import InterviewBlueprintCreate
from app.schemas.interview_history import (
    AnswerEvaluationResponse,
    ConversationTurnHistoryResponse,
    InterviewSessionHistoryDetail,
    InterviewSessionHistoryItem,
    InterviewSessionHistoryPage,
    InterviewReportPreview,
)
from app.schemas.interview_session import InterviewSessionCreate
from app.repositories.interview_repository import InterviewRepository
from app.repositories.resume_repository import ResumeRepository
from app.repositories.job_description_repository import JobDescriptionRepository
from app.core.config import settings
from app.core.interview_design import (
    RUBRIC_VERSION,
    calculate_report_scores,
    recommendation_for_score,
)
from app.schemas.candidate_profile import CandidateProfileCreate
from app.schemas.job_profile import JobProfileCreate
from app.services.candidate_profile_service import generate_candidate_profile
from app.services.interview_blueprint_service import generate_interview_blueprint
from app.services.job_profile_service import generate_job_profile
from app.services.document_parser_service import (
    DocumentParserError,
    extract_text,
)
from app.core.enums import InterviewStatus
from app.repositories.conversation_turn import ConversationTurnRepository
from app.schemas.interview_runtime_schema import QuestionResponse
from app.services.answer_evaluation_service import evaluate_answer
from app.schemas.conversation_turn import ConversationTurnCreate
from app.repositories.report_repository import ReportRepository
from app.services.interview_report_service import generate_interview_report
from app.schemas.report import InterviewReportResponse, ReportCreate

interview_repository = InterviewRepository()
resume_repository = ResumeRepository()
job_description_repository = JobDescriptionRepository()

candidate_profile_repository = CandidateProfileRepository()
job_profile_repository = JobProfileRepository()
interview_blueprint_repository = InterviewBlueprintRepository()
conversation_turn_repository = ConversationTurnRepository()
report_repository = ReportRepository()

def create_interview(
        db: Session,
        interview: InterviewSessionCreate,
        user_id: uuid.UUID,
) -> InterviewSession:
    return interview_repository.create(db, interview, user_id)


def get_interview_history_page(
    db: Session,
    user_id: uuid.UUID,
    limit: int,
    cursor: uuid.UUID | None,
) -> InterviewSessionHistoryPage:
    rows = interview_repository.get_history_page_for_user(
        db=db,
        user_id=user_id,
        limit=limit,
        cursor=cursor,
    )
    if rows is None:
        raise HTTPException(status_code=400, detail="Invalid session cursor.")

    has_more = len(rows) > limit
    page_rows = rows[:limit]
    items = [
        InterviewSessionHistoryItem(
            id=session.id,
            status=session.status,
            difficulty=session.difficulty,
            planned_duration_minutes=session.planned_duration_minutes,
            created_at=session.created_at,
            completed_at=session.completed_at,
            turn_count=turn_count,
            report_preview=(
                InterviewReportPreview(
                    overall_score=report.overall_score,
                    summary=report.report_json.get("summary", ""),
                    recommendation=report.report_json.get("recommendation", ""),
                    rubric_version=report.report_json.get("rubric_version"),
                )
                if report is not None
                else None
            ),
        )
        for session, report, turn_count in page_rows
    ]
    return InterviewSessionHistoryPage(
        items=items,
        next_cursor=items[-1].id if has_more and items else None,
    )


def get_interview_history_detail(
    db: Session,
    interview_session_id: uuid.UUID,
    user_id: uuid.UUID,
) -> InterviewSessionHistoryDetail:
    session = interview_repository.get_by_id_for_user(
        db=db,
        interview_session_id=interview_session_id,
        user_id=user_id,
    )
    if session is None:
        raise HTTPException(status_code=404, detail="Interview session not found.")

    report = report_repository.get_by_session_id(db, interview_session_id)
    report_response = None
    if report is not None:
        report_data = dict(report.report_json or {})
        report_data.setdefault("overall_score", report.overall_score)
        report_response = InterviewReportResponse.model_validate(report_data)

    return InterviewSessionHistoryDetail(
        id=session.id,
        status=session.status,
        difficulty=session.difficulty,
        planned_duration_minutes=session.planned_duration_minutes,
        created_at=session.created_at,
        completed_at=session.completed_at,
        turn_count=interview_repository.count_turns(db, interview_session_id),
        report=report_response,
    )


def get_interview_turn_history(
    db: Session,
    interview_session_id: uuid.UUID,
    user_id: uuid.UUID,
) -> list[ConversationTurnHistoryResponse]:
    session = interview_repository.get_by_id_for_user(
        db=db,
        interview_session_id=interview_session_id,
        user_id=user_id,
    )
    if session is None:
        raise HTTPException(status_code=404, detail="Interview session not found.")

    turns = conversation_turn_repository.get_by_session_id(
        db=db,
        interview_session_id=interview_session_id,
    )
    history = []
    for turn in turns:
        exchange = turn.exchange_json or {}
        evaluation = turn.evaluation_json
        history.append(ConversationTurnHistoryResponse(
            id=turn.id,
            interview_session_id=turn.interview_session_id,
            turn_number=turn.turn_number,
            created_at=turn.created_at,
            completed_at=turn.completed_at,
            section_title=exchange.get("section_title", exchange.get("section", "Interview")),
            question=exchange.get("question", ""),
            candidate_answer=exchange.get(
                "candidate_answer",
                exchange.get("answer", exchange.get("response", "")),
            ),
            evaluation=(
                AnswerEvaluationResponse.model_validate(evaluation)
                if evaluation is not None
                else None
            ),
        ))
    return history


def start_interview(
    db: Session,
    interview_session_id: uuid.UUID,
):
    """Prepare an interview, parallelizing the independent profile calls.

    Document lookup and parsing happen before any model call. Candidate and job
    profiles are independent computations, so they run concurrently; blueprint
    generation remains sequential because it consumes both profiles.
    """
    interview = interview_repository.get_by_id(
        db=db,
        interview_session_id=interview_session_id,
    )
    if interview is None:
        raise HTTPException(
            status_code=404,
            detail="Interview session not found.",
        )
    if interview.status != InterviewStatus.CREATED:
        raise HTTPException(
            status_code=400,
            detail="Interview preparation already started.",
        )

    # Fail early before changing session state or spending model tokens.
    resume = resume_repository.get_by_session_id(db, interview_session_id)
    if resume is None:
        raise HTTPException(status_code=404, detail="Resume not found.")

    job_description = job_description_repository.get_by_session_id(
        db, interview_session_id
    )
    if job_description is None:
        raise HTTPException(status_code=404, detail="Job description not found.")

    # Compare-and-set prevents two concurrent /start requests from both
    # spending tokens to prepare the same interview.
    if not interview_repository.claim_for_preparation(db, interview_session_id):
        raise HTTPException(
            status_code=409,
            detail="Interview preparation has already started.",
        )

    try:
        # Parsing and validation must complete before we invoke the LLM.
        resume_text = extract_text(Path(resume.storage_path))
        job_description_text = extract_text(Path(job_description.storage_path))

        if not resume_text.strip():
            raise DocumentParserError("The resume contains no readable text.")
        if not job_description_text.strip():
            raise DocumentParserError("The job description contains no readable text.")

        # These calls share no mutable state. Only the main thread touches the
        # SQLAlchemy Session; worker threads perform network/model operations.
        with ThreadPoolExecutor(
            max_workers=2,
            thread_name_prefix="interview-preparation",
        ) as executor:
            candidate_profile_future = executor.submit(
                generate_candidate_profile,
                resume_text,
            )
            job_profile_future = executor.submit(
                generate_job_profile,
                job_description_text,
            )

            candidate_profile = candidate_profile_future.result()
            job_profile = job_profile_future.result()

        candidate_profile_repository.create_or_update(
            db=db,
            candidate_profile=CandidateProfileCreate(
                interview_session_id=interview_session_id,
                profile_json=candidate_profile.model_dump(),
            ),
        )
        job_profile_repository.create_or_update(
            db=db,
            job_profile=JobProfileCreate(
                interview_session_id=interview_session_id,
                profile_json=job_profile.model_dump(),
            ),
        )

        blueprint = generate_interview_blueprint(
            candidate_profile=candidate_profile,
            job_profile=job_profile,
            duration_minutes=interview.planned_duration_minutes,
            difficulty=interview.difficulty,
        )

        interview_blueprint_repository.create_or_update(
            db=db,
            blueprint=InterviewBlueprintCreate(
                interview_session_id=interview_session_id,
                blueprint_json=blueprint.model_dump(),
                model_used=settings.sarvam_preparation_model or settings.sarvam_model,
            ),
        )

        interview_repository.update_status(
            db=db,
            interview_session_id=interview_session_id,
            new_status=InterviewStatus.READY,
        )
        return {"Message": "Interview Session Started Successfully"}

    except DocumentParserError as exc:
        interview_repository.update_status(
            db=db,
            interview_session_id=interview_session_id,
            new_status=InterviewStatus.CREATED,
        )
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        # Preparation is retryable: reset status so the user can correct the
        # input/provider issue and retry. Repository upserts make partial saved
        # profiles safe to replace on a subsequent attempt.
        interview_repository.update_status(
            db=db,
            interview_session_id=interview_session_id,
            new_status=InterviewStatus.CREATED,
        )
        if isinstance(
            exc,
            (LLMUnavailableError, LLMTimeoutError, LLMConnectionError, LLMRateLimitError),
        ):
            raise HTTPException(
                status_code=503,
                detail="AI model is temporarily unavailable. Please try again later.",
            ) from exc
        raise

def begin_interview(
    db: Session,
    interview_session_id: uuid.UUID,
):
    interview = interview_repository.get_by_id(
        db=db,
        interview_session_id=interview_session_id,
    )

    if interview is None:
        raise HTTPException(
            status_code=404,
            detail="Interview session not found.",
        )

    if interview.status not in [InterviewStatus.READY, InterviewStatus.IN_PROGRESS]:
        raise HTTPException(
            status_code=400,
            detail="Interview is not ready to begin.",
        )

    blueprint = interview_blueprint_repository.get_by_session_id(
        db=db,
        interview_session_id=interview_session_id,
    )

    if blueprint is None:
        raise HTTPException(
            status_code=404,
            detail="Interview blueprint not found.",
        )
    if blueprint.blueprint_json.get("rubric_version") != RUBRIC_VERSION:
        raise HTTPException(
            status_code=409,
            detail=(
                "This interview uses an older scoring rubric and cannot be "
                "scored consistently. Please start a new interview."
            ),
        )

    last_turn = conversation_turn_repository.get_last_turn(
        db=db,
        interview_session_id=interview_session_id,
    )

    if last_turn is not None:
        raise HTTPException(
            status_code=400,
            detail="Interview is already in progress.",
        )

    if interview.status == InterviewStatus.READY:
        interview_repository.update_status(
            db=db,
            interview_session_id=interview_session_id,
            new_status=InterviewStatus.IN_PROGRESS,
        )

    sections = blueprint.blueprint_json["sections"]

    first_section = sections[0]
    first_question = first_section["questions"][0]

    return QuestionResponse(
    turn_number=1,
    section_title=first_section["title"],
    question=first_question["question"],
)


def submit_answer(
    db: Session,
    interview_session_id: uuid.UUID,
    answer: str,
):
    interview = interview_repository.get_by_id(db = db, interview_session_id = interview_session_id)

    if interview is None:
        raise HTTPException(
            status_code=404,
            detail="Interview session not found.",
        )

    if interview.status != InterviewStatus.IN_PROGRESS:
        raise HTTPException(
            status_code=400,
            detail="Interview is not in progress.",
        )
    
    blueprint = interview_blueprint_repository.get_by_session_id(
        db = db,
        interview_session_id = interview_session_id
    )
    if blueprint is None:
        raise HTTPException(
            status_code = 404,
            detail = 'Interview Blueprint details not found'
        )
    if blueprint.blueprint_json.get("rubric_version") != RUBRIC_VERSION:
        raise HTTPException(
            status_code=409,
            detail=(
                "This interview uses an older scoring rubric and cannot be "
                "scored consistently. Please start a new interview."
            ),
        )
    
    sections = blueprint.blueprint_json["sections"]

    questions = []

    for section in sections:
        for question in section["questions"]:
            questions.append(
                {
                    "section_title": section["title"],
                    "question": question,
                }
            )
    
    last_turn = conversation_turn_repository.get_last_turn(db = db, interview_session_id = interview_session_id)
    if last_turn is None:
        question_index = 0
        turn_number = 1
    else:
        question_index = last_turn.turn_number
        turn_number = last_turn.turn_number + 1
    
    current = questions[question_index]

    section_title = current["section_title"]
    current_question = current["question"]

    evaluation = evaluate_answer(
        question=current_question,
        candidate_answer=answer,
    )

    next_question_index = question_index + 1
    is_final_answer = next_question_index >= len(questions)
    evaluation_json = evaluation.model_dump(mode="json")
    answer_exchange = {
        "section_title": section_title,
        "question": current_question["question"],
        "candidate_answer": answer,
    }
    report_data = None
    report = None
    overall_score = None

    if is_final_answer:
        previous_turns = conversation_turn_repository.get_by_session_id(
            db=db,
            interview_session_id=interview_session_id,
        )
        if len(previous_turns) + 1 != len(questions):
            raise HTTPException(
                status_code=500,
                detail="Saved answers do not match the generated interview question count.",
            )
        candidate_profile_entry = candidate_profile_repository.get_by_session_id(
            db=db,
            interview_session_id=interview_session_id,
        )

        job_profile_entry = job_profile_repository.get_by_session_id(
            db=db,
            interview_session_id=interview_session_id,
        )

        if candidate_profile_entry is None or job_profile_entry is None:
            raise HTTPException(
                status_code=500,
                detail="Interview preparation data is missing for report generation.",
            )

        try:
            calculated_scores = calculate_report_scores(
                [
                    *(turn.evaluation_json or {} for turn in previous_turns),
                    evaluation_json,
                ]
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=500,
                detail=f"Could not calculate a valid interview score: {exc}",
            ) from exc

        narrative = generate_interview_report(
            blueprint=blueprint.blueprint_json,
            conversation_turns=[
                {
                    "exchange": turn.exchange_json,
                    "evaluation": turn.evaluation_json,
                }
                for turn in previous_turns
            ] + [{"exchange": answer_exchange, "evaluation": evaluation_json}],
        )
        overall_score = float(calculated_scores["overall_score"])
        report_data = {
            "rubric_version": RUBRIC_VERSION,
            **calculated_scores,
            "strengths": narrative.strengths,
            "areas_for_improvement": narrative.areas_for_improvement,
            "summary": narrative.summary,
            "recommendation": recommendation_for_score(overall_score),
        }
        report = InterviewReportResponse.model_validate(report_data)

    conversation_turn_repository.create(
        db=db,
        conversation_turn=ConversationTurnCreate(
            interview_session_id=interview_session_id,
            turn_number=turn_number,
            exchange_json=answer_exchange,
            evaluation_json=evaluation_json,
        ),
    )

    if is_final_answer:
        if report_data is None or report is None or overall_score is None:
            raise RuntimeError("Final interview report was not prepared.")
        report_repository.create(
            db=db,
            report=ReportCreate(
                interview_session_id=interview_session_id,
                overall_score=overall_score,
                report_json=report_data,
                pdf_storage_path=None,
            ),
        )

        interview_repository.update_status(
            db=db,
            interview_session_id=interview_session_id,
            new_status=InterviewStatus.COMPLETED,
        )

        return {
            "interview_completed": True,
            "report": report.model_dump(),
        }

    next_question = questions[next_question_index]
    return {
        "interview_completed": False,
        "current_question": QuestionResponse(
            turn_number=turn_number + 1,
            section_title=next_question["section_title"],
            question=next_question["question"]["question"],
        ),
    }


    
