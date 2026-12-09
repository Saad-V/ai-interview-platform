import logging
import uuid

from app.models.interview_event import InterviewEvent

logger = logging.getLogger(__name__)


def record_interview_event(session_id: uuid.UUID, version: int | None, kind: str, **detail):
    from app.db.session import session_local

    try:
        with session_local.begin() as db:
            db.add(InterviewEvent(interview_session_id=session_id, runtime_version=version, kind=kind, detail=detail))
    except Exception:
        logger.exception("Could not record interview event %s.", kind)
