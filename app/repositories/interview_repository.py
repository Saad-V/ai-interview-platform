import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, func, or_, select, update
from app.core.config import settings
from app.models.candidate_profile import CandidateProfile
from app.models.job_profile import JobProfile
from app.models.interview_blueprint import InterviewBlueprint
from app.models.interview_session import InterviewSession
from app.models.conversation_turn import ConversationTurn
from app.models.report import Report
from app.models.commerce import BillingPolicy
from app.services.billing import organization_lock, reserve_attempt
from app.services.organization_access import interview_visible_to
from app.core.enums import InterviewStatus
from app.schemas.interview_session import InterviewSessionCreate
from app.schemas.interview_blueprint import InterviewBlueprintCreate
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
            organization_id=interview.organization_id,
        )
        db.add(interview_session)
        try:
            if interview.organization_id is not None:
                organization_lock(db, interview.organization_id)
                policy_id = db.scalar(select(BillingPolicy.id).where(BillingPolicy.organization_id == interview.organization_id))
                if policy_id is not None:
                    db.flush()
                    reserve_attempt(db, interview.organization_id, interview_session.id)
            db.commit()
            db.refresh(interview_session)
        except Exception as e:
            db.rollback()
            raise e
        return interview_session

    def claim_for_preparation(
        self,
        db: Session,
        interview_session_id: uuid.UUID,
        token: uuid.UUID | None = None,
    ) -> bool:
        """Claim a new interview or recover an expired preparation."""
        now = datetime.now(timezone.utc)
        duration = timedelta(seconds=settings.interview_preparation_lease_seconds)
        try:
            updated_rows = (
                db.query(InterviewSession)
                .filter(
                    InterviewSession.id == interview_session_id,
                    or_(InterviewSession.status == InterviewStatus.CREATED, and_(
                        InterviewSession.status == InterviewStatus.PARSING,
                        or_(
                            InterviewSession.preparation_expires_at <= now,
                            and_(InterviewSession.preparation_expires_at.is_(None), InterviewSession.updated_at < now - duration),
                        ),
                    )),
                )
                .update(
                    {
                        InterviewSession.status: InterviewStatus.PARSING,
                        InterviewSession.preparation_token: token or uuid.uuid4(),
                        InterviewSession.preparation_expires_at: now + duration,
                    },
                    synchronize_session=False,
                )
            )
            if updated_rows != 1:
                db.rollback()
                return False
            db.commit()
            return True
        except Exception:
            db.rollback()
            raise

    def complete_preparation(
        self, db: Session, interview_session_id: uuid.UUID, token: uuid.UUID,
        candidate: dict, job: dict, blueprint: InterviewBlueprintCreate,
    ) -> bool:
        interview = db.scalar(select(InterviewSession).where(
            InterviewSession.id == interview_session_id, InterviewSession.status == InterviewStatus.PARSING,
            InterviewSession.preparation_token == token,
        ).with_for_update())
        if interview is None:
            db.rollback()
            return False
        if interview.candidate_profile is None:
            interview.candidate_profile = CandidateProfile(profile_json=candidate)
        else:
            interview.candidate_profile.profile_json = candidate
        if interview.job_profile is None:
            interview.job_profile = JobProfile(profile_json=job)
        else:
            interview.job_profile.profile_json = job
        if interview.interview_blueprint is None:
            interview.interview_blueprint = InterviewBlueprint(
                blueprint_json=blueprint.blueprint_json, model_used=blueprint.model_used,
            )
        else:
            interview.interview_blueprint.blueprint_json = blueprint.blueprint_json
            interview.interview_blueprint.model_used = blueprint.model_used
        interview.status = InterviewStatus.READY
        interview.preparation_token = None
        interview.preparation_expires_at = None
        db.commit()
        return True

    def release_preparation(self, db: Session, interview_session_id: uuid.UUID, token: uuid.UUID):
        db.rollback()
        db.execute(update(InterviewSession).where(
            InterviewSession.id == interview_session_id, InterviewSession.status == InterviewStatus.PARSING,
            InterviewSession.preparation_token == token,
        ).values(status=InterviewStatus.CREATED, preparation_token=None, preparation_expires_at=None))
        db.commit()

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

    def get_by_id(
        self,
        db: Session,
        interview_session_id: str,
    ) -> InterviewSession | None:
        return (
            db.query(InterviewSession)
            .filter(InterviewSession.id == interview_session_id)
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
                interview_visible_to(user_id),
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
            .filter(interview_visible_to(user_id))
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
