import uuid
import logging
import json
import hashlib
from time import monotonic
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from pathlib import Path
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.providers.errors import (
    LLMConfigurationError,
    LLMProviderError,
    LLMConnectionError,
    LLMRateLimitError,
    LLMTimeoutError,
    LLMUnavailableError,
)
from app.models.interview_session import InterviewSession
from app.models.campaign import CampaignAttempt, ResumeVersion
from app.models.organization import OrganizationStudent
from app.repositories.interview_blueprint_repository import InterviewBlueprintRepository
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
from app.services.candidate_profile_service import generate_candidate_profile
from app.services.interview_blueprint_service import generate_interview_blueprint
from app.services.job_profile_service import generate_job_profile
from app.services.document_parser_service import (
    DocumentParserError,
    extract_text,
)
from app.core.enums import InterviewStatus
from app.core.interview_design import RUBRIC_VERSION
from app.repositories.conversation_turn import ConversationTurnRepository
from app.schemas.interview_runtime_schema import QuestionResponse, SubmitAnswerRequest, SubmitAnswerResponse
from app.ai.schemas import CandidateProfileSchema, LiveInterviewDecisionSchema
from app.repositories.interview_runtime_repository import InterviewRuntimeRepository
from app.services.interview_runtime.controller import (
    build_interview_controller_context,
    decide_next_action,
)
from app.services.interview_runtime.question_selector import (
    direct_question,
    flatten_question_bank,
    grounded_followup,
    repeated_question,
    select_next_question,
)
from app.services.interview_runtime.state import (
    create_initial_runtime_state,
    elapsed_seconds,
    question_response,
)
from app.repositories.report_repository import ReportRepository
from app.schemas.report import InterviewReportResponse, ReportCreate
from app.services.report_evidence import public_answer_evaluation

interview_repository = InterviewRepository()
resume_repository = ResumeRepository()
job_description_repository = JobDescriptionRepository()

interview_blueprint_repository = InterviewBlueprintRepository()
conversation_turn_repository = ConversationTurnRepository()
report_repository = ReportRepository()
runtime_repository = InterviewRuntimeRepository()
logger = logging.getLogger(__name__)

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
        answer = exchange.get("candidate_answer", exchange.get("answer", exchange.get("response", "")))
        history.append(ConversationTurnHistoryResponse(
            id=turn.id,
            interview_session_id=turn.interview_session_id,
            turn_number=turn.turn_number,
            created_at=turn.created_at,
            completed_at=turn.completed_at,
            section_title=exchange.get("section_title", exchange.get("section", "Interview")),
            question=exchange.get("question", ""),
            question_type=exchange.get("question_type", "MAIN"),
            candidate_answer=answer,
            evaluation=(
                AnswerEvaluationResponse.model_validate(public_answer_evaluation(evaluation, answer))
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
    if interview.status not in {InterviewStatus.CREATED, InterviewStatus.PARSING}:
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
    token = uuid.uuid4()
    if not interview_repository.claim_for_preparation(db, interview_session_id, token):
        raise HTTPException(
            status_code=409,
            detail="Interview preparation is in progress. Retry after it finishes.",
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
        campaign_context = None
        configuration = {}
        saved_profile = None
        if getattr(interview, "organization_id", None) is not None:
            attempt = db.scalar(select(CampaignAttempt).where(CampaignAttempt.session_id == interview_session_id))
            if attempt is not None:
                version = db.get(ResumeVersion, attempt.resume_version_id)
                if version.profile:
                    saved_profile = CandidateProfileSchema.model_validate(version.profile)
                configuration = attempt.campaign_settings
                branch = db.scalar(select(OrganizationStudent.department).where(
                    OrganizationStudent.organization_id == interview.organization_id,
                    OrganizationStudent.user_id == attempt.student_id,
                ))
                campaign_context = json.dumps({
                    "configuration": configuration, "resume_match": attempt.match,
                    "roster_branch": branch,
                })
        with ThreadPoolExecutor(
            max_workers=2,
            thread_name_prefix="interview-preparation",
        ) as executor:
            candidate_profile_future = None if saved_profile else executor.submit(
                copy_context().run, generate_candidate_profile,
                resume_text,
            )
            job_profile_future = executor.submit(
                copy_context().run, generate_job_profile,
                job_description_text,
            )

            candidate_profile = saved_profile if saved_profile is not None else candidate_profile_future.result()
            job_profile = job_profile_future.result()

        blueprint = generate_interview_blueprint(
            candidate_profile=candidate_profile,
            job_profile=job_profile,
            duration_minutes=interview.planned_duration_minutes,
            difficulty=interview.difficulty,
            **({"campaign_context": campaign_context} if campaign_context is not None else {}),
        )

        # Keep the role with the plan so follow-ups and scoring use the same
        # target even if the organization edits the campaign later.
        job = job_profile.model_dump()
        plan = blueprint.model_dump()
        plan["role_context"] = {
            "role": configuration.get("role") or job.get("role", ""),
            "assessment_focus": (configuration.get("criteria") or "")[:600],
        }
        if not interview_repository.complete_preparation(
            db=db,
            interview_session_id=interview_session_id,
            token=token,
            candidate=candidate_profile.model_dump(),
            job=job,
            blueprint=InterviewBlueprintCreate(
                interview_session_id=interview_session_id,
                blueprint_json=plan,
                model_used=settings.sarvam_preparation_model or settings.sarvam_model,
            ),
        ):
            raise HTTPException(409, "Interview preparation was restarted. Reconnect to continue.")
        return {"Message": "Interview Session Started Successfully"}

    except DocumentParserError as exc:
        interview_repository.release_preparation(db, interview_session_id, token)
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        interview_repository.release_preparation(db, interview_session_id, token)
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
        raise HTTPException(status_code=404, detail="Interview session not found.")

    # Repeated begin calls are idempotent. Older sessions created before the
    # adaptive runtime migration are upgraded from their persisted answer count.
    if interview.status == InterviewStatus.IN_PROGRESS:
        state = interview.runtime_state_json
        if state and state.get("current_question"):
            return question_response(state, action=state.get("last_action", "START"), duration_minutes=interview.planned_duration_minutes)

        blueprint = interview_blueprint_repository.get_by_session_id(
            db=db,
            interview_session_id=interview_session_id,
        )
        if blueprint is None:
            raise HTTPException(status_code=404, detail="Interview blueprint not found.")

        try:
            question_bank = flatten_question_bank(blueprint.blueprint_json)
        except (KeyError, TypeError, ValueError) as exc:
            raise HTTPException(
                status_code=409,
                detail="The legacy interview blueprint is invalid. Start a new interview.",
            ) from exc

        previous_turns = conversation_turn_repository.get_by_session_id(
            db=db,
            interview_session_id=interview_session_id,
        )
        answered_count = len(previous_turns)
        if answered_count >= len(question_bank):
            raise HTTPException(
                status_code=409,
                detail="This legacy interview has no unanswered planned questions. Review its history.",
            )

        recovered_state = create_initial_runtime_state(question_bank)
        completed_ids = [item["question_id"] for item in question_bank[:answered_count]]
        current_question = question_bank[answered_count]
        recovered_state.update(
            {
                "turn_number": answered_count + 1,
                "completed_main_question_ids": completed_ids,
                "asked_question_ids": [
                    item["question_id"] for item in question_bank[: answered_count + 1]
                ],
                "current_question": {
                    **current_question,
                    "question_type": "MAIN",
                    "main_question_number": answered_count + 1,
                    "parent_question_id": None,
                },
            }
        )
        if not runtime_repository.initialize_legacy_runtime(
            db=db,
            interview_session_id=interview_session_id,
            runtime_state=recovered_state,
        ):
            db.expire_all()
            latest = interview_repository.get_by_id(db, interview_session_id)
            latest_state = latest.runtime_state_json if latest else None
            if latest_state and latest_state.get("current_question"):
                return question_response(
                    latest_state,
                    action=latest_state.get("last_action", "START"), duration_minutes=latest.planned_duration_minutes,
                )
            raise HTTPException(status_code=409, detail="Interview runtime could not be initialized.")

        return question_response(recovered_state, action="START", duration_minutes=interview.planned_duration_minutes)

    if interview.status != InterviewStatus.READY:
        raise HTTPException(status_code=400, detail="Interview is not ready to begin.")

    blueprint = interview_blueprint_repository.get_by_session_id(
        db=db,
        interview_session_id=interview_session_id,
    )
    if blueprint is None:
        raise HTTPException(status_code=404, detail="Interview blueprint not found.")

    try:
        question_bank = flatten_question_bank(blueprint.blueprint_json)
        initial_state = create_initial_runtime_state(question_bank)
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=409,
            detail="The interview blueprint is invalid. Please prepare the interview again.",
        ) from exc

    if not runtime_repository.start_runtime(
        db=db,
        interview_session_id=interview_session_id,
        runtime_state=initial_state,
    ):
        # Another begin request may have won the compare-and-set.
        db.expire_all()
        latest = interview_repository.get_by_id(db, interview_session_id)
        if latest and latest.status == InterviewStatus.IN_PROGRESS and latest.runtime_state_json:
            return question_response(
                latest.runtime_state_json,
                action=latest.runtime_state_json.get("last_action", "START"), duration_minutes=latest.planned_duration_minutes,
            )
        raise HTTPException(status_code=409, detail="Interview has already been started.")

    return question_response(initial_state, action="START", duration_minutes=interview.planned_duration_minutes)


def _fallback_live_decision() -> LiveInterviewDecisionSchema:
    """Continue safely with the planned question if the live model is unavailable."""
    return LiveInterviewDecisionSchema(
        action="ADVANCE",
        reason="Live controller unavailable; used deterministic question progression.",
    )


def _merge_topics(existing: list[str], incoming: list[str], *, limit: int = 20) -> list[str]:
    values: dict[str, str] = {}
    for item in [*existing, *incoming]:
        clean = " ".join(str(item).split()).strip()
        if clean:
            values.setdefault(clean.casefold(), clean)
    return list(values.values())[-limit:]


def submit_answer(
    db: Session,
    interview_session_id: uuid.UUID,
    answer: str,
    *,
    request: SubmitAnswerRequest | None = None,
):
    if request is None or request.submission_id is None:
        return _submit_answer(db, interview_session_id, answer)
    fingerprint = hashlib.sha256(f"{request.input_mode}\0{answer.strip()}".encode()).hexdigest()
    lease, saved = runtime_repository.claim_answer(db, interview_session_id, request, fingerprint)
    if saved is not None:
        return saved
    try:
        return _submit_answer(db, interview_session_id, answer, receipt_token=lease, request=request)
    except Exception:
        runtime_repository.release_answer(db, lease)
        raise


def _pending_report(interview_session_id: uuid.UUID, answer_count: int) -> ReportCreate:
    return ReportCreate(
        interview_session_id=interview_session_id,
        overall_score=None,
        pdf_storage_path=None,
        report_json={
            "rubric_version": RUBRIC_VERSION,
            "overall_score": None,
            "technical_score": None,
            "communication_score": None,
            "total_awarded_score": None,
            "total_maximum_score": None,
            "question_count": answer_count,
            "strengths": [],
            "areas_for_improvement": [],
            "summary": "Your interview is complete. Answer evaluations and the final report are being prepared.",
            "recommendation": "",
            "report_status": "PENDING",
            "evaluation_status": "PENDING",
            "evaluated_answer_count": 0,
            "failed_answer_count": 0,
        },
    )


def finish_interview(db: Session, interview: InterviewSession):
    if interview.status in {InterviewStatus.COMPLETED, InterviewStatus.FAILED}:
        return
    if interview.status != InterviewStatus.IN_PROGRESS or not interview.runtime_state_json:
        raise HTTPException(409, "Only an active interview can be finished.")
    version = interview.runtime_version
    answered = interview_repository.count_turns(db, interview.id)
    report = _pending_report(interview.id, answered) if answered else None
    state = {**interview.runtime_state_json, "version": version + 1, "current_question": None, "last_action": "END"}
    if not runtime_repository.complete_without_answer(db, interview.id, version, state, report):
        db.refresh(interview)
        if interview.status not in {InterviewStatus.COMPLETED, InterviewStatus.FAILED}:
            raise HTTPException(409, "The interview changed. Reconnect and try again.")


def _submit_answer(
    db: Session,
    interview_session_id: uuid.UUID,
    answer: str,
    *,
    receipt_token: uuid.UUID | None = None,
    request: SubmitAnswerRequest | None = None,
):
    submission_started = monotonic()
    interview = interview_repository.get_by_id(
        db=db,
        interview_session_id=interview_session_id,
    )
    if interview is None:
        raise HTTPException(status_code=404, detail="Interview session not found.")
    if interview.status != InterviewStatus.IN_PROGRESS:
        raise HTTPException(status_code=400, detail="Interview is not in progress.")

    answer = answer.strip()
    if not answer:
        raise HTTPException(status_code=422, detail="Answer must not be empty.")
    if len(answer) > 8000:
        raise HTTPException(status_code=422, detail="Answer exceeds the 8000-character limit.")

    state = interview.runtime_state_json
    required_state_keys = {
        "schema_version", "version", "started_at", "turn_number",
        "current_question", "asked_question_ids", "completed_main_question_ids",
        "covered_topics", "missing_topics", "probe_count",
        "clarification_count", "consecutive_followups", "total_main_questions",
    }
    if (
        not isinstance(state, dict)
        or not required_state_keys.issubset(state)
        or not state.get("current_question")
        or state.get("schema_version") != 1
        or int(state.get("version", -1)) != int(interview.runtime_version or 0)
    ):
        raise HTTPException(
            status_code=409,
            detail="Adaptive interview state is missing or inconsistent. Please start a new interview.",
        )

    blueprint_record = interview_blueprint_repository.get_by_session_id(
        db=db,
        interview_session_id=interview_session_id,
    )
    if blueprint_record is None:
        raise HTTPException(status_code=404, detail="Interview blueprint not found.")

    try:
        question_bank = flatten_question_bank(blueprint_record.blueprint_json)
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(status_code=409, detail="The interview question bank is invalid.") from exc

    current = state["current_question"]
    if request and (current["question_id"], state["version"]) != (request.question_id, request.runtime_version):
        raise HTTPException(409, "This question is no longer current. Reconnect before answering.")
    current_main_id = current.get("parent_question_id") or current.get("question_id")
    asked_ids = list(state.get("asked_question_ids", []))
    remaining_questions = [item for item in question_bank if item["question_id"] not in asked_ids]
    elapsed = elapsed_seconds(state)
    remaining_seconds = interview.planned_duration_minutes * 60 - elapsed

    previous_turns = conversation_turn_repository.get_by_session_id(
        db=db,
        interview_session_id=interview_session_id,
        recent_limit=4 if "asked_followups" in state else 120,
    )
    recent_turns = [turn.exchange_json or {} for turn in previous_turns]
    asked_followups = list(state["asked_followups"]) if "asked_followups" in state else [
        str(turn.get("question", "")) for turn in recent_turns if turn.get("question_type") == "FOLLOW_UP"
    ]
    if current["question_type"] == "FOLLOW_UP" and current["question"] not in asked_followups:
        asked_followups.append(current["question"])
    context = build_interview_controller_context(
        role_context=blueprint_record.blueprint_json.get("role_context"),
        current_question=current,
        candidate_answer=answer,
        recent_turns=recent_turns,
        remaining_questions=remaining_questions,
        covered_topics=list(state.get("covered_topics", [])),
        missing_topics=list(state.get("missing_topics", [])),
        remaining_seconds=remaining_seconds,
        probe_count=int(state.get("probe_count", 0)),
        clarification_count=int(state.get("clarification_count", 0)),
        consecutive_followups=int(state.get("consecutive_followups", 0)),
    )

    controller_started = monotonic()
    try:
        decision = decide_next_action(context) if remaining_seconds > 0 else _fallback_live_decision()
    except LLMProviderError as exc:
        if isinstance(exc, LLMConfigurationError):
            raise
        logger.warning(
            "Live interview controller failed; advancing deterministically (%s).",
            type(exc).__name__,
        )
        decision = _fallback_live_decision()
    controller_ms = round((monotonic() - controller_started) * 1000) if remaining_seconds > 0 else None

    action = decision.action
    probe_count = int(state.get("probe_count", 0))
    clarification_count = int(state.get("clarification_count", 0))
    consecutive_followups = int(state.get("consecutive_followups", 0))

    # Hard limits are enforced by the backend, not trusted to model compliance.
    if action == "PROBE" and (probe_count >= 2 or consecutive_followups >= 2):
        action = "ADVANCE"
    elif action == "CLARIFY" and (clarification_count >= 1 or consecutive_followups >= 2):
        action = "ADVANCE"

    remaining_seconds = interview.planned_duration_minutes * 60 - elapsed_seconds(state)
    remaining_sections = {item["section_category"] for item in remaining_questions}
    assessed_sections = {item["section_category"] for item in question_bank if item["question_id"] in asked_ids}
    uncovered_sections = remaining_sections - assessed_sections
    if action in {"PROBE", "CLARIFY"} and remaining_seconds < 35 + len(uncovered_sections) * 45:
        action = "ADVANCE"
    if remaining_seconds <= 0 or decision.candidate_requested_stop:
        action = "END"
    elif action == "END":
        # Prevent an unsupported model decision from prematurely ending the session.
        action = "ADVANCE"

    covered_topics = _merge_topics(
        list(state.get("covered_topics", [])), decision.covered_topics
    )
    missing_topics = _merge_topics(
        list(state.get("missing_topics", [])), decision.missing_topics
    )
    covered_keys = {topic.casefold() for topic in covered_topics}
    missing_topics = [
        topic for topic in missing_topics if topic.casefold() not in covered_keys
    ]

    next_state = dict(state)
    next_state["version"] = int(state.get("version", 0)) + 1
    next_state["covered_topics"] = covered_topics
    next_state["missing_topics"] = missing_topics
    next_state["asked_followups"] = asked_followups
    next_state["turn_number"] = int(state["turn_number"]) + 1
    next_state["last_action"] = action
    next_state["probe_count"] = probe_count
    next_state["clarification_count"] = clarification_count
    next_state["consecutive_followups"] = consecutive_followups

    completed_main_ids = list(state.get("completed_main_question_ids", []))
    completed = False
    report_create = None

    if action in {"PROBE", "CLARIFY"}:
        follow_up = direct_question(decision.follow_up_question or "")
        previously_asked = asked_followups + [str(turn.get("question", "")) for turn in recent_turns]
        if (
            len(follow_up) < 10
            or repeated_question(follow_up, previously_asked + [current["question"]] + [row["question"] for row in question_bank])
            or not grounded_followup(follow_up, current, answer)
        ):
            action = "ADVANCE"
            next_state["last_action"] = action
        else:
            if action == "PROBE":
                next_state["probe_count"] = probe_count + 1
            else:
                next_state["clarification_count"] = clarification_count + 1
            next_state["consecutive_followups"] = consecutive_followups + 1
            next_state["follow_up_count"] = int(state.get("follow_up_count", 0)) + 1
            asked_followups.append(follow_up)
            next_state["current_question"] = {
                "question_id": f"{current_main_id}:followup:{state['turn_number']}",
                "section_category": current.get("section_category", "FOLLOW_UP"),
                "section_title": current["section_title"],
                "question": follow_up,
                "expected_topics": decision.missing_topics or current.get("expected_topics", []),
                "difficulty": current.get("difficulty", interview.difficulty.value),
                "question_type": "FOLLOW_UP",
                "main_question_number": current["main_question_number"],
                "parent_question_id": current_main_id,
            }

    if action in {"ADVANCE", "END"}:
        if current_main_id and current_main_id not in completed_main_ids:
            completed_main_ids.append(current_main_id)
        next_state["completed_main_question_ids"] = completed_main_ids
        next_state["section_coverage"] = {
            category: sum(item["question_id"] in completed_main_ids for item in question_bank if item["section_category"] == category)
            for category in {item["section_category"] for item in question_bank}
        }
        next_state["probe_count"] = 0
        next_state["clarification_count"] = 0
        next_state["consecutive_followups"] = 0

        next_main = None if action == "END" or remaining_seconds <= 0 else select_next_question(
            question_bank,
            asked_question_ids=asked_ids,
            covered_topics=covered_topics,
            missing_topics=missing_topics,
            recent_questions=asked_followups,
            prioritize_coverage=bool(uncovered_sections and remaining_seconds < 90 + len(uncovered_sections) * 75),
        )
        if next_main is None:
            completed = True
        else:
            asked_ids.append(next_main["question_id"])
            next_state["asked_question_ids"] = asked_ids
            next_state["current_question"] = {
                **next_main,
                "question_type": "MAIN",
                "main_question_number": len(completed_main_ids) + 1,
                "parent_question_id": None,
            }

    exchange = {
        "question_id": current["question_id"],
        "question_type": current["question_type"],
        "parent_question_id": current.get("parent_question_id"),
        "section_title": current["section_title"],
        "question": current["question"],
        "difficulty": current.get("difficulty", interview.difficulty.value),
        "expected_topics": current.get("expected_topics", []),
        "candidate_answer": answer,
        "controller_action": action,
        "controller_reason": decision.reason,
        "input_mode": request.input_mode if request else "typed",
    }

    if completed:
        next_state["current_question"] = None
        next_state["last_action"] = "END"
        next_state["completed_main_question_ids"] = completed_main_ids
        report_create = _pending_report(interview_session_id, int(state["turn_number"]))
    response = {
        "interview_completed": completed,
        "current_question": None if completed else question_response(next_state, action=action, duration_minutes=interview.planned_duration_minutes),
        "report": InterviewReportResponse.model_validate(report_create.report_json).model_dump() if report_create else None,
        "action": "END" if completed else action,
    }
    receipt_fields = {}
    if receipt_token is not None:
        receipt_fields = {
            "receipt_token": receipt_token,
            "response": SubmitAnswerResponse.model_validate(response).model_dump(mode="json"),
            "voice_metrics": request.voice_metrics.model_dump(exclude_none=True) if request and request.voice_metrics else None,
            "timings": {
                "controller_ms": controller_ms,
                "answer_processing_ms": round((monotonic() - submission_started) * 1000),
            },
        }

    if not runtime_repository.persist_answer_transition(
        db=db,
        interview_session_id=interview_session_id,
        expected_version=int(interview.runtime_version or 0),
        next_state=next_state,
        turn_number=int(state["turn_number"]),
        exchange_json=exchange,
        completed=completed,
        report=report_create,
        **receipt_fields,
    ):
        raise HTTPException(
            status_code=409,
            detail="Another answer was submitted for this interview. Refresh and continue from the latest question.",
        )

    return response
