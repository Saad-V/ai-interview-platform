import uuid

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.conversation_turn import ConversationTurn
from app.schemas.conversation_turn import ConversationTurnCreate


class ConversationTurnRepository:

    def insert_if_unanswered(
        self,
        db: Session,
        conversation_turn: ConversationTurnCreate,
    ) -> bool:
        statement = (
            insert(ConversationTurn)
            .values(**conversation_turn.model_dump())
            .on_conflict_do_nothing(constraint="uq_turn_per_session")
            .returning(ConversationTurn.id)
        )
        return db.execute(statement).scalar_one_or_none() is not None

    def get_by_turn_number(
        self, db: Session, interview_session_id: uuid.UUID, turn_number: int
    ) -> ConversationTurn | None:
        return (
            db.query(ConversationTurn)
            .filter_by(interview_session_id=interview_session_id, turn_number=turn_number)
            .one_or_none()
        )

    def get_by_session_id(
    self,
    db: Session,
    interview_session_id: uuid.UUID,
    ) -> list[ConversationTurn]:
        return (
            db.query(ConversationTurn)
            .filter(
                ConversationTurn.interview_session_id == interview_session_id
            )
            .order_by(
                ConversationTurn.turn_number.asc()
            )
            .all()
        )
    
    
    def get_last_turn(
    self,
    db: Session,
    interview_session_id: uuid.UUID,
    ) -> ConversationTurn | None:
        return (
            db.query(ConversationTurn)
            .filter(
                ConversationTurn.interview_session_id == interview_session_id
            )
            .order_by(
                ConversationTurn.turn_number.desc()
            )
            .first()
        )