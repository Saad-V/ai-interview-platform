import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, func, or_, update
from app.models.interview_session import InterviewSession
from app.models.conversation_turn import ConversationTurn
from app.models.report import Report
from app.core.enums import InterviewStatus
from app.schemas.interview_session import InterviewSessionCreate
from sqlalchemy.orm import Session


class InterviewRepository:

    def create(
        self,
        db: Session,
        interview: InterviewSessionCreate,
        user_id: uuid.UUID,
    ) -> InterviewSession:
        interview_session = InterviewSession(
            difficulty=interview.difficulty,
            planned_duration_minutes=interview.planned_duration_minutes,
            user_id=user_id,
        )
        db.add(interview_session)
        try:
            db.commit()
            db.refresh(interview_session)
        except Exception as e:
            db.rollback()
            raise e
        return interview_session
    
    def update_status(
        self,
        db: Session,
        interview_session_id: str,
        new_status: InterviewStatus,
    ) -> InterviewSession | None:
        interview_session = (
            db.query(InterviewSession)
            .filter(InterviewSession.id == interview_session_id)
            .first()
        )
        if interview_session:
            interview_session.status = new_status
            if new_status == InterviewStatus.COMPLETED:
                interview_session.completed_at = datetime.now(timezone.utc)
            try:
                db.commit()
                db.refresh(interview_session)
            except Exception as e:
                db.rollback()
                raise e
        return interview_session
    
    def claim_preparation(self, db: Session, session_id: uuid.UUID) -> datetime | None:
        """Atomically reclaim abandoned work after the browser's six-minute wait."""
        statement = (
            update(InterviewSession)
            .where(
                InterviewSession.id == session_id,
                or_(
                    InterviewSession.status == InterviewStatus.CREATED,
                    and_(
                        InterviewSession.status == InterviewStatus.PARSING,
                        InterviewSession.updated_at < func.now() - timedelta(minutes=6),
                    ),
                ),
            )
            .values(status=InterviewStatus.PARSING, updated_at=func.clock_timestamp())
            .returning(InterviewSession.updated_at)
            .execution_options(synchronize_session=False)
        )
        return db.execute(statement).scalar_one_or_none()

    def owns_preparation(self, db: Session, session_id: uuid.UUID, claimed_at: datetime) -> bool:
        # Hold the row lock through the following repository write, never during AI work.
        return db.query(InterviewSession.id).filter(
            InterviewSession.id == session_id,
            InterviewSession.status == InterviewStatus.PARSING,
            InterviewSession.updated_at == claimed_at,
        ).with_for_update().first() is not None

    def transition_status(
        self,
        db: Session,
        interview_session_id: uuid.UUID,
        expected_status: InterviewStatus,
        new_status: InterviewStatus,
    ) -> bool:
        """Apply a status change only from the expected state, within the caller's transaction."""
        values: dict[str, InterviewStatus | datetime] = {"status": new_status}
        if new_status == InterviewStatus.COMPLETED:
            values["completed_at"] = datetime.now(timezone.utc)
        statement = (
            update(InterviewSession)
            .where(
                InterviewSession.id == interview_session_id,
                InterviewSession.status == expected_status,
            )
            .values(**values)
            .returning(InterviewSession.id)
        )
        return db.execute(statement).scalar_one_or_none() is not None

    def get_by_id(
        self,
        db: Session,
        interview_session_id: str,
    ) -> InterviewSession | None:
        return (
            db.query(InterviewSession)
            .filter(InterviewSession.id == interview_session_id)
            .populate_existing()
            .first()
        )

    def get_by_id_for_user(
        self,
        db: Session,
        interview_session_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> InterviewSession | None:
        return (
            db.query(InterviewSession)
            .filter(
                InterviewSession.id == interview_session_id,
                InterviewSession.user_id == user_id,
            )
            .first()
        )

    def get_history_page_for_user(
        self,
        db: Session,
        user_id: uuid.UUID,
        limit: int,
        cursor: uuid.UUID | None,
    ) -> list[tuple[InterviewSession, Report | None, int]] | None:
        query = (
            db.query(
                InterviewSession,
                Report,
                db.query(func.count(ConversationTurn.id))
                .filter(
                    ConversationTurn.interview_session_id == InterviewSession.id
                )
                .correlate(InterviewSession)
                .scalar_subquery()
                .label("turn_count"),
            )
            .outerjoin(
                Report,
                Report.interview_session_id == InterviewSession.id,
            )
            .filter(InterviewSession.user_id == user_id)
        )

        if cursor is not None:
            cursor_session = self.get_by_id_for_user(db, cursor, user_id)
            if cursor_session is None:
                return None
            query = query.filter(
                or_(
                    InterviewSession.created_at < cursor_session.created_at,
                    and_(
                        InterviewSession.created_at == cursor_session.created_at,
                        InterviewSession.id < cursor_session.id,
                    ),
                )
            )

        return (
            query.order_by(
                InterviewSession.created_at.desc(),
                InterviewSession.id.desc(),
            )
            .limit(limit + 1)
            .all()
        )

    def count_turns(
        self,
        db: Session,
        interview_session_id: uuid.UUID,
    ) -> int:
        return (
            db.query(func.count(ConversationTurn.id))
            .filter(
                ConversationTurn.interview_session_id == interview_session_id
            )
            .scalar()
            or 0
        )
