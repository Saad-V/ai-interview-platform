from pydantic import ValidationError
from app.ai.schemas import CandidateProfileSchema, JobProfileSchema
import logging
import uuid
from contextlib import contextmanager
from pathlib import Path
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.ai.llm import AIServiceUnavailable, preparation_budget
from app.models.conversation_turn import ConversationTurn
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
from app.ai.llm import last_model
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
from app.services.document_parser_service import extract_text
from app.core.enums import InterviewStatus
from app.repositories.conversation_turn import ConversationTurnRepository
from app.schemas.interview_runtime_schema import QuestionResponse
from app.services.answer_evaluation_service import InvalidRubricEvaluation, evaluate_answer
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

@contextmanager
def _ai_request():
    try:
        yield
    except AIServiceUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "ai_unavailable",
                "message": "The AI service is temporarily unavailable. Please try again.",
            },
        ) from exc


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


def _saved_profile(row, schema):
    if row is None or not isinstance(row.profile_json, dict) or not row.profile_json:
        return None
    try:
        return schema.model_validate(row.profile_json)
    except ValidationError:
        return None


@preparation_budget()
def start_interview(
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

    success = {"Message": "Interview Session Started Successfully"}
    if interview.status == InterviewStatus.READY:
        return success

    claimed_at = interview_repository.claim_preparation(db, interview_session_id)
    if claimed_at is None:
        db.rollback()
        interview = interview_repository.get_by_id(db, interview_session_id)
        if interview is not None and interview.status == InterviewStatus.READY:
            return success
        raise HTTPException(
            status_code=409,
            detail="Interview preparation is already underway or the interview has begun.",
        )
    db.commit()

    logger = logging.getLogger(__name__)

    def check_owner():
        if not interview_repository.owns_preparation(db, interview_session_id, claimed_at):
            raise HTTPException(status_code=409, detail="Another attempt took over preparation.")

    stage = "documents"
    try:
        resume = resume_repository.get_by_session_id(
            db, interview_session_id
        )

        if resume is None:
            raise HTTPException(
                status_code=404,
                detail="Resume not found.",
            )

        job_description = job_description_repository.get_by_session_id(
            db, interview_session_id
        )

        if job_description is None:
            raise HTTPException(
                status_code=404,
                detail="Job description not found.",
            )

        # ---------------- Resume ----------------

        resume_path = Path(resume.storage_path)
        job_path = Path(job_description.storage_path)
        duration = interview.planned_duration_minutes
        difficulty = interview.difficulty
        candidate_profile = _saved_profile(
            candidate_profile_repository.get_by_session_id(db, interview_session_id),
            CandidateProfileSchema,
        )
        job_profile = _saved_profile(
            job_profile_repository.get_by_session_id(db, interview_session_id),
            JobProfileSchema,
        )
        db.commit()

        if candidate_profile is None:
            stage = "candidate profile"
            logger.info("Preparing %s for %s", stage, interview_session_id)

            with _ai_request():
                candidate_profile = generate_candidate_profile(extract_text(resume_path))

            check_owner()
            candidate_profile_repository.create_or_update(
                db=db,
                candidate_profile=CandidateProfileCreate(
                    interview_session_id=interview_session_id,
                    profile_json=candidate_profile.model_dump(),
                ),
            )
            db.commit()

        if job_profile is None:
            stage = "job profile"
            logger.info("Preparing %s for %s", stage, interview_session_id)

            with _ai_request():
                job_profile = generate_job_profile(extract_text(job_path))

            check_owner()
            job_profile_repository.create_or_update(
                db=db,
                job_profile=JobProfileCreate(
                    interview_session_id=interview_session_id,
                    profile_json=job_profile.model_dump(),
                ),
            )
            db.commit()

        stage = "blueprint"
        logger.info("Preparing %s for %s", stage, interview_session_id)

        with _ai_request():
            blueprint = generate_interview_blueprint(
                candidate_profile=candidate_profile,
                job_profile=job_profile,
                duration_minutes=duration,
                difficulty=difficulty,
            )

        check_owner()
        interview_blueprint_repository.create_or_update(
            db=db,
            blueprint=InterviewBlueprintCreate(
                interview_session_id=interview_session_id,
                blueprint_json=blueprint.model_dump(),
                model_used=last_model(),
            ),
        )

        check_owner()
        interview_repository.update_status(
            db=db,
            interview_session_id=interview_session_id,
            new_status=InterviewStatus.READY,
        )

        return success
    except Exception as exc:
        logger.warning("Preparation failed for %s during %s (%s)", interview_session_id, stage, type(exc).__name__)
        db.rollback()
        if interview_repository.owns_preparation(db, interview_session_id, claimed_at):
            interview_repository.transition_status(
                db, interview_session_id, InterviewStatus.PARSING, InterviewStatus.CREATED
            )
        db.commit()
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

    if interview.status == InterviewStatus.READY:
        started = interview_repository.transition_status(
            db, interview_session_id, InterviewStatus.READY, InterviewStatus.IN_PROGRESS
        )
        db.commit()
        if not started:
            interview = interview_repository.get_by_id(db, interview_session_id)
            if interview is None or interview.status != InterviewStatus.IN_PROGRESS:
                raise HTTPException(status_code=409, detail="Interview status changed while starting.")

    last_turn = conversation_turn_repository.get_last_turn(
        db=db,
        interview_session_id=interview_session_id,
    )

    if last_turn is not None:
        raise HTTPException(
            status_code=400,
            detail="Interview is already in progress.",
        )

    sections = blueprint.blueprint_json["sections"]

    first_section = sections[0]
    first_question = first_section["questions"][0]

    return QuestionResponse(
        turn_number=1,
        section_title=first_section["title"],
        question=first_question["question"],
    )


def _next_question_response(questions: list[dict], turn_number: int) -> dict:
    next_question = questions[turn_number]
    return {
        "interview_completed": False,
        "current_question": QuestionResponse(
            turn_number=turn_number + 1,
            section_title=next_question["section_title"],
            question=next_question["question"]["question"],
        ),
    }


def _replay_answer(
    db: Session,
    interview_session_id: uuid.UUID,
    turn: ConversationTurn | None,
    answer: str,
    questions: list[dict],
) -> dict:
    if turn is None:
        raise HTTPException(status_code=409, detail="This interview is missing a previously saved answer.")
    exchange = turn.exchange_json
    saved_answer = exchange.get("candidate_answer", exchange.get("answer", exchange.get("response")))
    if not isinstance(saved_answer, str) or saved_answer.strip() != answer:
        raise HTTPException(status_code=409, detail="A different answer has already been saved for this question.")

    if turn.turn_number < len(questions):
        return _next_question_response(questions, turn.turn_number)

    report = report_repository.get_by_session_id(db, interview_session_id)
    interview = interview_repository.get_by_id(db, interview_session_id)
    if report is None or interview is None or interview.status != InterviewStatus.COMPLETED:
        raise HTTPException(status_code=409, detail="The final answer was saved without a completed interview report.")
    report_data = dict(report.report_json or {})
    report_data.setdefault("overall_score", report.overall_score)
    return {
        "interview_completed": True,
        "report": InterviewReportResponse.model_validate(report_data).model_dump(),
    }


def submit_answer(
    db: Session,
    interview_session_id: uuid.UUID,
    turn_number: int,
    answer: str,
):
    interview = interview_repository.get_by_id(db, interview_session_id)
    if interview is None:
        raise HTTPException(status_code=404, detail="Interview session not found.")

    blueprint = interview_blueprint_repository.get_by_session_id(db, interview_session_id)
    if blueprint is None:
        raise HTTPException(status_code=404, detail="Interview blueprint not found.")

    questions = [
        {"section_title": section["title"], "question": question}
        for section in blueprint.blueprint_json["sections"]
        for question in section["questions"]
    ]
    if not 1 <= turn_number <= len(questions):
        raise HTTPException(status_code=422, detail="Turn number is outside this interview's question range.")

    last_turn = conversation_turn_repository.get_last_turn(db, interview_session_id)
    last_turn_number = last_turn.turn_number if last_turn else 0
    if turn_number <= last_turn_number:
        saved_turn = (
            last_turn if turn_number == last_turn_number
            else conversation_turn_repository.get_by_turn_number(db, interview_session_id, turn_number)
        )
        return _replay_answer(db, interview_session_id, saved_turn, answer, questions)

    if interview.status != InterviewStatus.IN_PROGRESS:
        raise HTTPException(status_code=400, detail="Interview is not in progress.")
    if turn_number != last_turn_number + 1:
        raise HTTPException(status_code=409, detail="This question is not the current unanswered question.")
    if blueprint.blueprint_json.get("rubric_version") != RUBRIC_VERSION:
        raise HTTPException(
            status_code=409,
            detail=(
                "This interview uses an older scoring rubric and cannot be "
                "scored consistently. Please start a new interview."
            ),
        )

    current = questions[turn_number - 1]
    current_question = current["question"]
    try:
        with _ai_request():
            evaluation = evaluate_answer(question=current_question, candidate_answer=answer)
    except InvalidRubricEvaluation as exc:
        raise HTTPException(
            status_code=502,
            detail={
                "code": "invalid_evaluation",
                "message": "The AI evaluation did not meet the scoring rubric. Please try again.",
            },
        ) from exc

    evaluation_json = evaluation.model_dump(mode="json")
    answer_exchange = {
        "section_title": current["section_title"],
        "question": current_question["question"],
        "candidate_answer": answer,
    }
    report_record = None
    if turn_number == len(questions):
        previous_turns = [
            turn for turn in conversation_turn_repository.get_by_session_id(db, interview_session_id)
            if turn.turn_number < turn_number
        ]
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

        with _ai_request():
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
        report_record = ReportCreate(
            interview_session_id=interview_session_id,
            overall_score=overall_score,
            report_json=report_data,
        )
        response = {"interview_completed": True, "report": report.model_dump()}
    else:
        response = _next_question_response(questions, turn_number)

    # The unique turn constraint chooses the winning request after AI generation.
    # A conflicting insert waits for that transaction to commit or roll back.
    try:
        inserted = conversation_turn_repository.insert_if_unanswered(
            db=db,
            conversation_turn=ConversationTurnCreate(
                interview_session_id=interview_session_id,
                turn_number=turn_number,
                exchange_json=answer_exchange,
                evaluation_json=evaluation_json,
            ),
        )
        if inserted:
            if report_record is not None:
                report_repository.create(db=db, report=report_record)
                if not interview_repository.transition_status(
                    db, interview_session_id, InterviewStatus.IN_PROGRESS, InterviewStatus.COMPLETED
                ):
                    raise HTTPException(status_code=409, detail="Interview status changed during finalization.")
            db.commit()
            return response
    except Exception:
        db.rollback()
        raise

    db.rollback()
    saved_turn = conversation_turn_repository.get_by_turn_number(db, interview_session_id, turn_number)
    return _replay_answer(db, interview_session_id, saved_turn, answer, questions)
