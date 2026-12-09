import uuid

from fastapi import HTTPException
from sqlalchemy import exists, or_, select
from sqlalchemy.orm import Session

from app.models.interview_session import InterviewSession
from app.models.organization import Organization, OrganizationMembership, OrganizationRole, PlatformAdministrator

MEMBERSHIP_MANAGERS = {OrganizationRole.OWNER, OrganizationRole.ADMINISTRATOR}
ROSTER_READERS = MEMBERSHIP_MANAGERS | {OrganizationRole.COORDINATOR}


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
    *,
    for_practice: bool = False,
) -> OrganizationMembership:
    result = db.execute(
        select(OrganizationMembership, Organization.practice_enabled)
        .join(Organization, Organization.id == OrganizationMembership.organization_id)
        .where(
            OrganizationMembership.organization_id == organization_id,
            OrganizationMembership.user_id == user_id,
            OrganizationMembership.role == OrganizationRole.STUDENT,
            OrganizationMembership.active.is_(True),
            Organization.active.is_(True),
        )
    ).first()
    if result is None:
        raise HTTPException(404, "Student workspace not found.")
    membership, practice_enabled = result
    if for_practice and not practice_enabled:
        raise HTTPException(403, "Practice interviews are disabled for this organization.")
    return membership
