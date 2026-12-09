import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.core.enums import InterviewStatus
from app.db.dependencies import get_db
from app.models.interview_session import InterviewSession
from app.models.organization import Organization, OrganizationAuditEvent, OrganizationMembership, OrganizationRole
from app.models.user import User
from app.schemas.organization import (
    MemberCreate, MemberUpdate, MemberView, OrganizationCreate, OrganizationDashboard, OrganizationUpdate,
    OrganizationView, PlatformDashboard, ProfileUpdate, StudentDashboard, StudentProfile, WorkspaceAccess, WorkspaceView,
)
from app.services.organization_access import MEMBERSHIP_MANAGERS, ROSTER_READERS, is_platform_admin, require_student_workspace

router = APIRouter(tags=["Organization workspaces"])
Database = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]


def require_platform_admin(db: Database, user: CurrentUser) -> User:
    if not is_platform_admin(db, user.id):
        raise HTTPException(403, "Platform administrator access required.")
    return user


PlatformAdmin = Annotated[User, Depends(require_platform_admin)]


def record_event(db: Session, organization_id: uuid.UUID, actor_id: uuid.UUID, action: str, resource_id: uuid.UUID):
    db.add(OrganizationAuditEvent(
        organization_id=organization_id, actor_user_id=actor_id, action=action, resource_id=resource_id,
    ))


def commit(db: Session, conflict: str):
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, conflict) from exc


def require_staff(
    db: Session, organization_id: uuid.UUID, user_id: uuid.UUID, *, roles=None, lock=False,
) -> OrganizationMembership:
    query = select(Organization).where(Organization.id == organization_id, Organization.active.is_(True))
    if lock:
        query = query.with_for_update()
    if db.scalar(query) is None:
        raise HTTPException(404, "Organization workspace not found.")
    member = db.scalar(select(OrganizationMembership).where(
        OrganizationMembership.organization_id == organization_id,
        OrganizationMembership.user_id == user_id,
        OrganizationMembership.active.is_(True),
        OrganizationMembership.role != OrganizationRole.STUDENT,
    ))
    if member is None:
        raise HTTPException(404, "Organization workspace not found.")
    if roles is not None and member.role not in roles:
        raise HTTPException(403, "Your organization role does not permit this action.")
    return member


@router.get("/workspaces", response_model=WorkspaceAccess)
def list_workspaces(db: Database, user: CurrentUser):
    memberships = db.execute(
        select(Organization, OrganizationMembership.role)
        .join(OrganizationMembership, OrganizationMembership.organization_id == Organization.id)
        .where(OrganizationMembership.user_id == user.id, OrganizationMembership.active.is_(True), Organization.active.is_(True))
        .order_by(Organization.name, Organization.id)
    )
    return WorkspaceAccess(
        user_id=user.id,
        platform_admin=is_platform_admin(db, user.id),
        organizations=[
            WorkspaceView(
                **OrganizationView.model_validate(organization).model_dump(),
                role=role,
                can_manage_members=role in MEMBERSHIP_MANAGERS,
            )
            for organization, role in memberships
        ],
    )


@router.get("/platform/organizations", response_model=list[OrganizationView])
def list_organizations(db: Database, admin: PlatformAdmin):
    return db.scalars(select(Organization).order_by(Organization.name, Organization.id)).all()


@router.post("/platform/organizations", response_model=OrganizationView, status_code=201)
def create_organization(payload: OrganizationCreate, db: Database, admin: PlatformAdmin):
    if db.get(User, payload.owner_user_id) is None:
        raise HTTPException(404, "Owner account not found.")
    organization = Organization(id=uuid.uuid4(), **payload.model_dump(exclude={"owner_user_id"}))
    db.add(organization)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Organization slug is already in use.") from exc
    db.add(OrganizationMembership(
        organization_id=organization.id, user_id=payload.owner_user_id, role=OrganizationRole.OWNER,
    ))
    record_event(db, organization.id, admin.id, "organization.created", organization.id)
    commit(db, "Organization could not be created.")
    return organization


@router.patch("/platform/organizations/{organization_id}", response_model=OrganizationView)
def update_organization(organization_id: uuid.UUID, payload: OrganizationUpdate, db: Database, admin: PlatformAdmin):
    organization = db.scalar(select(Organization).where(Organization.id == organization_id).with_for_update())
    if organization is None:
        raise HTTPException(404, "Organization not found.")
    updates = payload.model_dump(exclude_none=True)
    if updates:
        for field, value in updates.items():
            setattr(organization, field, value)
        record_event(db, organization.id, admin.id, "organization.updated", organization.id)
        commit(db, "Organization could not be updated.")
    return organization


def interview_counts(db: Session, *filters) -> dict[str, int]:
    interviews, completed = db.execute(select(
        func.count(InterviewSession.id),
        func.count(InterviewSession.id).filter(InterviewSession.status == InterviewStatus.COMPLETED),
    ).where(*filters)).one()
    return {"interviews": interviews, "completed_interviews": completed}


def student_counts(db: Session, *filters) -> dict[str, int]:
    total, active = db.execute(select(
        func.count(OrganizationMembership.id),
        func.count(OrganizationMembership.id).filter(OrganizationMembership.active.is_(True), Organization.active.is_(True)),
    ).join(Organization, Organization.id == OrganizationMembership.organization_id).where(
        OrganizationMembership.role == OrganizationRole.STUDENT, *filters,
    )).one()
    return {"total_students": total, "active_students": active}


@router.get("/platform/dashboard", response_model=PlatformDashboard)
def platform_dashboard(db: Database, admin: PlatformAdmin):
    total, active = db.execute(select(
        func.count(Organization.id), func.count(Organization.id).filter(Organization.active.is_(True)),
    )).one()
    return PlatformDashboard(
        organizations=total, active_organizations=active, **student_counts(db),
        **interview_counts(db, InterviewSession.organization_id.is_not(None)),
    )


@router.get("/organizations/{organization_id}/dashboard", response_model=OrganizationDashboard)
def organization_dashboard(organization_id: uuid.UUID, db: Database, user: CurrentUser):
    require_staff(db, organization_id, user.id)
    return OrganizationDashboard(
        **student_counts(db, OrganizationMembership.organization_id == organization_id),
        **interview_counts(db, InterviewSession.organization_id == organization_id),
    )


@router.get("/organizations/{organization_id}/members", response_model=list[MemberView])
def list_members(organization_id: uuid.UUID, db: Database, user: CurrentUser):
    actor = require_staff(db, organization_id, user.id, roles=ROSTER_READERS)
    query = select(OrganizationMembership).where(OrganizationMembership.organization_id == organization_id)
    if actor.role == OrganizationRole.COORDINATOR:
        query = query.where(OrganizationMembership.role == OrganizationRole.STUDENT)
    return db.scalars(query.order_by(OrganizationMembership.role, OrganizationMembership.user_id)).all()


def check_role_write(actor: OrganizationMembership, target_role: OrganizationRole):
    if target_role == OrganizationRole.OWNER:
        raise HTTPException(403, "Owner membership requires a separate ownership transfer.")
    if actor.role != OrganizationRole.OWNER and target_role == OrganizationRole.ADMINISTRATOR:
        raise HTTPException(403, "Only an owner can manage administrator memberships.")


def check_student_fields(role: OrganizationRole, values: dict):
    if role != OrganizationRole.STUDENT and any(values.get(key) is not None for key in ("student_number", "department")):
        raise HTTPException(422, "Enrollment fields are available for student memberships only.")


@router.post("/organizations/{organization_id}/members", response_model=MemberView, status_code=201)
def create_member(organization_id: uuid.UUID, payload: MemberCreate, db: Database, user: CurrentUser):
    actor = require_staff(db, organization_id, user.id, roles=MEMBERSHIP_MANAGERS, lock=True)
    check_role_write(actor, payload.role)
    values = payload.model_dump()
    check_student_fields(payload.role, values)
    if db.get(User, payload.user_id) is None:
        raise HTTPException(404, "Account not found.")
    member = OrganizationMembership(id=uuid.uuid4(), organization_id=organization_id, **values)
    db.add(member)
    record_event(db, organization_id, user.id, "membership.created", member.id)
    commit(db, "This account or student number is already enrolled.")
    return member


@router.patch("/organizations/{organization_id}/members/{member_user_id}", response_model=MemberView)
def update_member(organization_id: uuid.UUID, member_user_id: uuid.UUID, payload: MemberUpdate, db: Database, user: CurrentUser):
    actor = require_staff(db, organization_id, user.id, roles=MEMBERSHIP_MANAGERS, lock=True)
    member = db.scalar(select(OrganizationMembership).where(
        OrganizationMembership.organization_id == organization_id, OrganizationMembership.user_id == member_user_id,
    ))
    if member is None:
        raise HTTPException(404, "Membership not found.")
    check_role_write(actor, OrganizationRole(member.role))
    role = payload.role or OrganizationRole(member.role)
    check_role_write(actor, role)
    if (member.role == OrganizationRole.STUDENT) != (role == OrganizationRole.STUDENT):
        raise HTTPException(422, "An existing membership cannot change between staff and student.")
    updates = payload.model_dump(exclude_unset=True)
    check_student_fields(role, updates)
    for field, value in updates.items():
        if value is not None or field in {"student_number", "department"}:
            setattr(member, field, value)
    record_event(db, organization_id, user.id, "membership.updated", member.id)
    commit(db, "This student number is already enrolled.")
    return member


@router.get("/student/organizations/{organization_id}/dashboard", response_model=StudentDashboard)
def student_dashboard(organization_id: uuid.UUID, db: Database, user: CurrentUser):
    member = require_student_workspace(db, organization_id, user.id)
    return StudentDashboard(
        profile=StudentProfile.model_validate(member),
        **interview_counts(db, InterviewSession.organization_id == organization_id, InterviewSession.user_id == user.id),
    )


@router.patch("/student/organizations/{organization_id}/profile", response_model=StudentProfile)
def update_student_profile(organization_id: uuid.UUID, payload: ProfileUpdate, db: Database, user: CurrentUser):
    member = require_student_workspace(db, organization_id, user.id)
    for field, value in payload.model_dump(mode="json", exclude_unset=True).items():
        setattr(member, field, value)
    record_event(db, organization_id, user.id, "student.profile.updated", member.id)
    commit(db, "Profile could not be updated.")
    return member
