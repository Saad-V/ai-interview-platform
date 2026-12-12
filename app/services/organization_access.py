import uuid

from fastapi import HTTPException
from sqlalchemy import exists, or_, select
from sqlalchemy.orm import Session

from app.models.campaign import CampaignAttempt
from app.models.interview_session import InterviewSession
from app.models.organization import Organization, OrganizationMembership, OrganizationRole, PlatformAdministrator
from app.models.user import User

MEMBERSHIP_MANAGERS = {OrganizationRole.OWNER, OrganizationRole.ADMINISTRATOR}
ROSTER_READERS = MEMBERSHIP_MANAGERS | {OrganizationRole.COORDINATOR}
INVITATION_REQUIRED = "Open the interview invitation link shared by your organization."


def can_start_personal_interview(db: Session, user: User) -> bool:
    return user.account_type == "legacy" and not db.scalar(select(exists().where(
        OrganizationMembership.user_id == user.id,
        OrganizationMembership.role == OrganizationRole.STUDENT,
    )))


def is_campaign_interview(db: Session, interview: InterviewSession) -> bool:
    return interview.organization_id is not None and bool(db.scalar(select(exists().where(
        CampaignAttempt.session_id == interview.id,
        CampaignAttempt.organization_id == interview.organization_id,
        CampaignAttempt.student_id == interview.user_id,
    ))))


def is_platform_admin(db: Session, user_id: uuid.UUID) -> bool:
    return bool(db.scalar(select(exists().where(PlatformAdministrator.user_id == user_id))))


def active_student_memberships(user_id):
    return (
        select(OrganizationMembership.organization_id)
        .join(Organization, Organization.id == OrganizationMembership.organization_id)
        .where(
            OrganizationMembership.user_id == user_id,
            OrganizationMembership.role == OrganizationRole.STUDENT,
            OrganizationMembership.active.is_(True),
            Organization.active.is_(True),
        )
    )


def interview_visible_to(user_id: uuid.UUID):
    return (InterviewSession.user_id == user_id) & or_(
        InterviewSession.organization_id.is_(None),
        InterviewSession.organization_id.in_(active_student_memberships(user_id)),
    )


def require_student_workspace(
    db: Session,
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
) -> OrganizationMembership:
    membership = db.scalar(
        select(OrganizationMembership)
        .join(Organization, Organization.id == OrganizationMembership.organization_id)
        .where(
            OrganizationMembership.organization_id == organization_id,
            OrganizationMembership.user_id == user_id,
            OrganizationMembership.role == OrganizationRole.STUDENT,
            OrganizationMembership.active.is_(True),
            Organization.active.is_(True),
        )
    )
    if membership is None:
        raise HTTPException(404, "Student workspace not found.")
    return membership
