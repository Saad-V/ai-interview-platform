import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.dependencies import get_db
from app.api.dependencies import get_current_user, require_owned_interview_session, require_playable_interview
from app.api.v1.integrations import email_origin
from app.core.enums import InterviewStatus
from app.models.integrations import ReportEmail
from app.models.report import Report
from app.models.user import User
from app.models.interview_session import InterviewSession
from app.services.usage_meter import session_scope, track_usage
from app.services.interview_room_submissions import save_support_issue
from app.services.organization_access import INVITATION_REQUIRED, can_start_personal_interview
from app.schemas.interview_runtime_schema import (
    SubmitAnswerRequest,
    SubmitAnswerResponse,
)
from app.schemas.interview_history import (
    ConversationTurnHistoryResponse,
    InterviewSessionHistoryDetail,
    InterviewSessionHistoryPage,
)
from app.schemas.interview_session import (
    InterviewCompletion,
    InterviewFeedback,
    InterviewSessionCreate,
    InterviewSessionResponse,
)
from app.schemas.report import InterviewReportResponse
from app.repositories.report_repository import ReportRepository
from app.services.interview_service import begin_interview as begin_interview_service
from app.services.interview_service import create_interview
from app.services.interview_service import finish_interview
from app.services.interview_service import (
    get_interview_history_detail,
    get_interview_history_page,
    get_interview_turn_history,
)
from app.services.interview_service import start_interview
from app.services.interview_service import submit_answer as submit_answer_service

router = APIRouter(
    prefix="/interview-sessions",
    tags=["Interview Sessions"],
)


@router.post(
    "/",
    response_model=InterviewSessionResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_interview_endpoint(
    interview: InterviewSessionCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if current_user.account_type == "organization":
        raise HTTPException(403, "Use a student account to start an interview.")
    if interview.organization_id is not None or not can_start_personal_interview(db, current_user):
        raise HTTPException(403, INVITATION_REQUIRED)
    return create_interview(
        db=db,
        interview=interview,
        user_id=current_user.id,
    )


@router.get("/", response_model=InterviewSessionHistoryPage)
def list_interview_sessions(
    limit: int = Query(default=20, ge=1, le=100),
    cursor: uuid.UUID | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return get_interview_history_page(
        db=db,
        user_id=current_user.id,
        limit=limit,
        cursor=cursor,
    )


@router.get(
    "/{session_id}",
    response_model=InterviewSessionHistoryDetail,
)
def get_interview_session_history(
    session_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return get_interview_history_detail(
        db=db,
        interview_session_id=session_id,
        user_id=current_user.id,
    )


@router.get("/{session_id}/report", response_model=InterviewReportResponse | None)
def get_interview_report(
    response: Response,
    db: Session = Depends(get_db),
    interview: InterviewSession = Depends(require_owned_interview_session),
):
    response.headers["Cache-Control"] = "private, no-store"
    report = ReportRepository().get_by_session_id(db, interview.id)
    if report is None:
        return None
    return {**(report.report_json or {}), "overall_score": report.overall_score}


@router.get(
    "/{session_id}/turns",
    response_model=list[ConversationTurnHistoryResponse],
)
def get_interview_session_turns(
    session_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return get_interview_turn_history(
        db=db,
        interview_session_id=session_id,
        user_id=current_user.id,
    )


@router.post(
    "/{session_id}/start",
)
def start_interview_session(
    session_id: uuid.UUID,
    db: Session = Depends(get_db),
    interview: InterviewSession = Depends(require_playable_interview),
):
    with track_usage(session_scope(db, interview, "preparation")):
        return start_interview(db=db, interview_session_id=session_id)

@router.post(
    "/{session_id}/begin",
    dependencies=[Depends(require_playable_interview)],
)
def begin_interview(
    session_id: uuid.UUID,
    db: Session = Depends(get_db),
):
    return begin_interview_service(
        db=db,
        interview_session_id=session_id,
    )

@router.post(
    "/{session_id}/answer",
    response_model=SubmitAnswerResponse,
)
def submit_answer(
    session_id: uuid.UUID,
    submit_answer_request: SubmitAnswerRequest,
    db: Session = Depends(get_db),
    interview: InterviewSession = Depends(require_playable_interview),
):
    if interview.organization_id is not None and (
        submit_answer_request.input_mode == "typed" or submit_answer_request.submission_id is None
    ):
        raise HTTPException(422, "Record your answer with the interview microphone.")
    with track_usage(session_scope(db, interview, "live_answer")):
        metadata = {"request": submit_answer_request} if submit_answer_request.submission_id is not None else {}
        return submit_answer_service(db=db, interview_session_id=session_id, answer=submit_answer_request.answer, **metadata)


@router.post("/{session_id}/support", status_code=status.HTTP_201_CREATED)
def submit_interview_issue(
    interview: InterviewSession = Depends(require_owned_interview_session),
    issue: str = Form(...),
    screenshot: UploadFile | None = File(None),
):
    return save_support_issue(interview, issue=issue, attachment=screenshot)


@router.post("/{session_id}/finish", status_code=status.HTTP_204_NO_CONTENT)
def finish(db: Session = Depends(get_db), interview: InterviewSession = Depends(require_playable_interview)):
    finish_interview(db, interview)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def require_finished_interview(interview: InterviewSession = Depends(require_owned_interview_session)):
    if interview.completed_at is None or interview.status not in {InterviewStatus.COMPLETED, InterviewStatus.FAILED}:
        raise HTTPException(409, "Finish the interview before opening this page.")
    return interview


@router.get("/{session_id}/completion", response_model=InterviewCompletion)
def get_completion(
    response: Response,
    db: Session = Depends(get_db),
    interview: InterviewSession = Depends(require_finished_interview),
):
    response.headers["Cache-Control"] = "private, no-store"
    row = db.execute(select(Report.report_json, ReportEmail.status)
                     .outerjoin(ReportEmail, ReportEmail.report_id == Report.id)
                     .where(Report.interview_session_id == interview.id)).one_or_none()
    report, email = "none", "unavailable"
    if row:
        state = row.report_json.get("report_status")
        if state == "FAILED":
            report = "failed"
        elif state in {"PENDING", "PROCESSING"}:
            report = "preparing"
        else:
            report = "ready"
        if row.status in {"sent", "delivered"}:
            email = "sent"
        elif row.status in {"failed", "bounced", "complained", "cancelled", "uncertain"}:
            email = "failed"
        elif (report == "preparing" or row.status in {"queued", "sending"}) and email_origin():
            email = "pending"
    return InterviewCompletion(
        report=report, email=email,
        feedback_submitted=interview.experience_rating is not None or bool(interview.experience_feedback),
    )


@router.put("/{session_id}/feedback", status_code=status.HTTP_204_NO_CONTENT)
def save_feedback(
    payload: InterviewFeedback,
    db: Session = Depends(get_db),
    interview: InterviewSession = Depends(require_finished_interview),
):
    if payload.rating is None and not payload.comments:
        raise HTTPException(422, "Choose a rating or enter a comment.")
    interview.experience_rating = payload.rating
    interview.experience_feedback = payload.comments or None
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
