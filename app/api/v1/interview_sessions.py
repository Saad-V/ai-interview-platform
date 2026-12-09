import uuid

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from app.db.dependencies import get_db
from app.api.dependencies import get_current_user, require_owned_interview_session
from app.models.user import User
from app.models.interview_session import InterviewSession
from app.services.usage_meter import session_scope, track_usage
from app.services.organization_access import require_student_workspace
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
    if interview.organization_id is not None:
        require_student_workspace(db, interview.organization_id, current_user.id, for_practice=True)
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
    interview: InterviewSession = Depends(require_owned_interview_session),
):
    with track_usage(session_scope(db, interview, "preparation")):
        return start_interview(db=db, interview_session_id=session_id)

@router.post(
    "/{session_id}/begin",
    dependencies=[Depends(require_owned_interview_session)],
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
    interview: InterviewSession = Depends(require_owned_interview_session),
):
    with track_usage(session_scope(db, interview, "live_answer")):
        metadata = {"request": submit_answer_request} if submit_answer_request.submission_id is not None else {}
        return submit_answer_service(db=db, interview_session_id=session_id, answer=submit_answer_request.answer, **metadata)


@router.post("/{session_id}/finish", status_code=status.HTTP_204_NO_CONTENT)
def finish(db: Session = Depends(get_db), interview: InterviewSession = Depends(require_owned_interview_session)):
    finish_interview(db, interview)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
