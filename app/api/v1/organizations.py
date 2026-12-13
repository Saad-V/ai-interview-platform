import uuid
from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.core.enums import InterviewStatus
from app.db.dependencies import get_db
from app.models.campaign import ResumeVersion
from app.models.interview_session import InterviewSession
from app.models.organization import Organization, OrganizationMembership, OrganizationRole, OrganizationStudent
from app.models.user import User
from app.schemas.auth import PlatformAccountEntry
from app.schemas.organization import (
    IssuedJoinCode, JoinCodeStatus, MemberCreate, MemberUpdate, MemberView, OrganizationCreate,
    OrganizationDashboard, OrganizationJoin, OrganizationStudentDetails, OrganizationUpdate,
    OrganizationView, PlatformDashboard, PlatformOrganizationDirectoryEntry, PlatformOrganizationView,
    PlatformStudentEntry, ProfileUpdate, RosterStudent, StudentDashboard, StudentProfile, StudentRecordWrite, StudentRosterPage,
    WorkspaceAccess, WorkspaceView,
)
from app.services.organization_access import (
    MEMBERSHIP_MANAGERS, ROSTER_READERS, can_start_personal_interview, is_platform_admin, require_student_workspace,
)
from app.services.organization_onboarding import (
    ACADEMIC_FIELDS, check_workspace_membership, issue_student_join_code, join_student_workspace, provision_organization, record_event,
    roster_record_for_email, sync_student_record,
)
from app.services.campaigns import roster_resume_scope

router = APIRouter(tags=["Organization workspaces"])
Database = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]


def require_platform_admin(db: Database, user: CurrentUser) -> User:
    if not is_platform_admin(db, user.id):
        raise HTTPException(403, "Platform administrator access required.")
    return user


PlatformAdmin = Annotated[User, Depends(require_platform_admin)]


def roster_has_resume():
    student = OrganizationStudent
    return select(ResumeVersion.id).where(
        ResumeVersion.organization_id == student.organization_id,
        or_(ResumeVersion.student_record_id == student.id, ResumeVersion.student_id == student.user_id),
    ).exists()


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
        can_start_personal_interview=can_start_personal_interview(db, user),
        organizations=[
            WorkspaceView(
                **OrganizationView.model_validate(organization).model_dump(),
                role=role,
                can_manage_members=role in MEMBERSHIP_MANAGERS,
            )
            for organization, role in memberships
        ],
    )


@router.get("/platform/organizations", response_model=list[PlatformOrganizationDirectoryEntry])
def list_organizations(db: Database, admin: PlatformAdmin, response: Response, include_deleted: bool = False):
    response.headers["Cache-Control"] = "private, no-store"
    active_students = select(func.count(OrganizationStudent.id)).where(
        OrganizationStudent.organization_id == Organization.id,
        OrganizationStudent.active.is_(True),
    ).correlate(Organization).scalar_subquery()
    query = select(Organization, active_students).order_by(Organization.name, Organization.id)
    owners = (
        select(OrganizationMembership.organization_id, User.email)
        .join(User, User.id == OrganizationMembership.user_id)
        .join(Organization, Organization.id == OrganizationMembership.organization_id)
        .where(OrganizationMembership.role == OrganizationRole.OWNER, OrganizationMembership.active.is_(True))
        .order_by(User.email)
    )
    if not include_deleted:
        query = query.where(Organization.deleted_at.is_(None))
        owners = owners.where(Organization.deleted_at.is_(None))
    owner_emails: dict[uuid.UUID, list[str]] = {}
    for organization_id, email in db.execute(owners):
        owner_emails.setdefault(organization_id, []).append(email)
    return [
        PlatformOrganizationDirectoryEntry(
            **PlatformOrganizationView.model_validate(organization).model_dump(),
            created_at=organization.created_at,
            owner_emails=owner_emails.get(organization.id, []),
            active_student_count=count,
        )
        for organization, count in db.execute(query)
    ]


@router.get("/platform/accounts", response_model=list[PlatformAccountEntry])
def list_accounts(
    db: Database, admin: PlatformAdmin, response: Response,
    q: Annotated[str, Query(max_length=320)] = "",
    account_type: Literal["legacy", "student", "organization"] | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    response.headers["Cache-Control"] = "private, no-store"
    search = q.strip()
    query = select(User.id, User.email, User.account_type, User.display_name, User.created_at)
    if account_type:
        query = query.where(User.account_type == account_type)
    if search:
        try:
            account_id = uuid.UUID(search)
        except ValueError:
            term = search.lower()
            query = query.where(or_(func.lower(User.email).contains(term, autoescape=True),
                                    func.lower(User.display_name).contains(term, autoescape=True)))
        else:
            query = query.where(User.id == account_id)
    accounts = db.execute(query.order_by(User.email, User.id).offset(offset).limit(limit)).mappings().all()
    if not accounts:
        return []
    workspaces = {}
    memberships = db.execute(
        select(OrganizationMembership.user_id, Organization.id, Organization.name, OrganizationMembership.role)
        .join(Organization, Organization.id == OrganizationMembership.organization_id)
        .where(OrganizationMembership.user_id.in_([account["id"] for account in accounts]),
               OrganizationMembership.active.is_(True), Organization.deleted_at.is_(None))
        .order_by(Organization.name, Organization.id)
    )
    for user_id, organization_id, name, role in memberships:
        workspaces.setdefault(user_id, []).append({"id": organization_id, "name": name, "role": role})
    return [{**account, "workspaces": workspaces.get(account["id"], [])} for account in accounts]


@router.get("/platform/students", response_model=list[PlatformStudentEntry])
def list_platform_students(
    db: Database, admin: PlatformAdmin, response: Response,
    q: Annotated[str, Query(max_length=320)] = "",
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
):
    response.headers["Cache-Control"] = "private, no-store"
    student = OrganizationStudent
    query = select(student, Organization.name, roster_has_resume()).join(
        Organization, Organization.id == student.organization_id,
    ).where(Organization.deleted_at.is_(None))
    term = q.strip().lower()
    if term:
        query = query.where(or_(*(
            func.lower(field).contains(term, autoescape=True)
            for field in (student.display_name, student.email, student.student_number, Organization.name)
        )))
    rows = db.execute(query.order_by(
        func.lower(student.display_name).asc().nulls_last(), student.email, student.id,
    ).offset(offset).limit(limit))
    return [
        PlatformStudentEntry(
            **RosterStudent.model_validate(record).model_copy(update={"has_resume": has_resume}).model_dump(),
            organization_name=name, created_at=record.created_at,
        )
        for record, name, has_resume in rows
    ]


@router.post("/platform/organizations", response_model=OrganizationView, status_code=201)
def create_organization(payload: OrganizationCreate, db: Database, admin: PlatformAdmin):
    try:
        organization = provision_organization(
            db, owner_id=payload.owner_user_id, actor_id=admin.id,
            name=payload.name, kind=payload.kind, slug=payload.slug,
        )
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Organization slug is already in use.") from exc
    commit(db, "Organization could not be created.")
    return organization


@router.patch("/platform/organizations/{organization_id}", response_model=OrganizationView)
def update_organization(organization_id: uuid.UUID, payload: OrganizationUpdate, db: Database, admin: PlatformAdmin):
    organization = db.scalar(select(Organization).where(Organization.id == organization_id).with_for_update())
    if organization is None or organization.deleted_at is not None:
        raise HTTPException(404, "Organization not found.")
    updates = payload.model_dump(exclude_none=True)
    if updates:
        for field, value in updates.items():
            setattr(organization, field, value)
        record_event(db, organization.id, admin.id, "organization.updated", organization.id)
        commit(db, "Organization could not be updated.")
    return organization


@router.delete("/platform/organizations/{organization_id}", status_code=204)
def delete_organization(organization_id: uuid.UUID, db: Database, admin: PlatformAdmin):
    organization = db.scalar(select(Organization).where(Organization.id == organization_id).with_for_update())
    if organization is None:
        raise HTTPException(404, "Organization not found.")
    if organization.deleted_at is None:
        organization.deleted_at = datetime.now(timezone.utc)
        organization.active = False
        organization.student_join_code_digest = None
        organization.student_join_code_expires_at = None
        record_event(db, organization.id, admin.id, "organization.deleted", organization.id)
        commit(db, "Organization could not be removed.")
    return Response(status_code=204)


@router.post("/platform/organizations/{organization_id}/restore", response_model=PlatformOrganizationView)
def restore_organization(organization_id: uuid.UUID, db: Database, admin: PlatformAdmin):
    organization = db.scalar(select(Organization).where(Organization.id == organization_id).with_for_update())
    if organization is None:
        raise HTTPException(404, "Organization not found.")
    if organization.deleted_at is not None:
        organization.deleted_at = None
        record_event(db, organization.id, admin.id, "organization.restored", organization.id)
        commit(db, "Organization could not be restored.")
    return organization


@router.post("/student/organizations/join", response_model=OrganizationView)
def join_organization(payload: OrganizationJoin, db: Database, user: CurrentUser):
    organization = join_student_workspace(db, user, payload.code)
    commit(db, "The student enrollment could not be saved.")
    return organization


@router.get("/organizations/{organization_id}/student-join-code", response_model=JoinCodeStatus)
def join_code_status(organization_id: uuid.UUID, db: Database, user: CurrentUser):
    require_staff(db, organization_id, user.id, roles=MEMBERSHIP_MANAGERS)
    organization = db.get(Organization, organization_id)
    return JoinCodeStatus(expires_at=organization.student_join_code_expires_at)


@router.post("/organizations/{organization_id}/student-join-code", response_model=IssuedJoinCode)
def rotate_join_code(organization_id: uuid.UUID, db: Database, user: CurrentUser, response: Response):
    require_staff(db, organization_id, user.id, roles=MEMBERSHIP_MANAGERS, lock=True)
    organization = db.get(Organization, organization_id)
    code = issue_student_join_code(organization)
    record_event(db, organization.id, user.id, "organization.student_join_code.issued", organization_id)
    commit(db, "The join code could not be created.")
    response.headers["Cache-Control"] = "private, no-store"
    return IssuedJoinCode(code=code, expires_at=organization.student_join_code_expires_at)


@router.delete("/organizations/{organization_id}/student-join-code", status_code=204)
def revoke_join_code(organization_id: uuid.UUID, db: Database, user: CurrentUser):
    require_staff(db, organization_id, user.id, roles=MEMBERSHIP_MANAGERS, lock=True)
    organization = db.get(Organization, organization_id)
    if organization.student_join_code_digest is not None:
        organization.student_join_code_digest = None
        organization.student_join_code_expires_at = None
        record_event(db, organization.id, user.id, "organization.student_join_code.revoked", organization_id)
        commit(db, "The join code could not be revoked.")
    return Response(status_code=204)


def interview_counts(db: Session, *filters) -> dict[str, int]:
    interviews, completed = db.execute(select(
        func.count(InterviewSession.id),
        func.count(InterviewSession.id).filter(InterviewSession.status == InterviewStatus.COMPLETED),
    ).where(*filters)).one()
    return {"interviews": interviews, "completed_interviews": completed}


def student_counts(db: Session, *filters) -> dict[str, int]:
    total, active = db.execute(select(
        func.count(OrganizationStudent.id),
        func.count(OrganizationStudent.id).filter(OrganizationStudent.active.is_(True), Organization.active.is_(True)),
    ).join(Organization, Organization.id == OrganizationStudent.organization_id).where(*filters)).one()
    return {"total_students": total, "active_students": active}


@router.get("/platform/dashboard", response_model=PlatformDashboard)
def platform_dashboard(db: Database, admin: PlatformAdmin):
    total, active = db.execute(select(
        func.count(Organization.id), func.count(Organization.id).filter(Organization.active.is_(True)),
    ).where(Organization.deleted_at.is_(None))).one()
    return PlatformDashboard(
        organizations=total, active_organizations=active, **student_counts(db),
        **interview_counts(db, InterviewSession.organization_id.is_not(None)),
    )


@router.get("/organizations/{organization_id}/dashboard", response_model=OrganizationDashboard)
def organization_dashboard(organization_id: uuid.UUID, db: Database, user: CurrentUser):
    require_staff(db, organization_id, user.id)
    return OrganizationDashboard(
        **student_counts(db, OrganizationStudent.organization_id == organization_id),
        **interview_counts(db, InterviewSession.organization_id == organization_id),
    )


@router.get("/organizations/{organization_id}/members", response_model=list[MemberView])
def list_members(organization_id: uuid.UUID, db: Database, user: CurrentUser):
    actor = require_staff(db, organization_id, user.id, roles=ROSTER_READERS)
    query = select(OrganizationMembership).where(OrganizationMembership.organization_id == organization_id)
    if actor.role == OrganizationRole.COORDINATOR:
        query = query.where(OrganizationMembership.role == OrganizationRole.STUDENT)
    return db.scalars(query.order_by(OrganizationMembership.role, OrganizationMembership.user_id)).all()


def academic_roster(organization_id: uuid.UUID):
    member = OrganizationMembership
    return select(
        member.user_id, member.role, member.active, member.display_name, member.student_number,
        member.department, member.semester, member.year_of_study, User.email,
    ).select_from(member).join(User, User.id == member.user_id).where(
        member.organization_id == organization_id, member.role == OrganizationRole.STUDENT,
    )


@router.get("/organizations/{organization_id}/students", response_model=StudentRosterPage)
def list_students(
    organization_id: uuid.UUID, db: Database, user: CurrentUser, response: Response,
    q: Annotated[str, Query(max_length=120)] = "",
    department: Annotated[str | None, Query(max_length=120)] = None,
    graduation_year: Annotated[int | None, Query(ge=1900, le=2200)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
):
    require_staff(db, organization_id, user.id, roles=ROSTER_READERS)
    response.headers["Cache-Control"] = "private, no-store"
    student = OrganizationStudent
    query = select(student, roster_has_resume()).where(student.organization_id == organization_id)
    if department:
        query = query.where(student.department == department)
    if graduation_year:
        query = query.where(student.graduation_year == graduation_year)
    term = q.strip().lower()
    if term:
        query = query.where(or_(
            func.lower(student.display_name).contains(term, autoescape=True),
            func.lower(student.student_number).contains(term, autoescape=True),
            func.lower(student.email).contains(term, autoescape=True),
        ))
    rows = db.execute(query.order_by(
        func.lower(student.display_name).asc().nulls_last(), student.student_number.asc().nulls_last(), student.id,
    ).offset(offset).limit(limit + 1)).all()
    groups = db.execute(select(student.department, student.graduation_year)
                        .where(student.organization_id == organization_id).distinct()).all()
    return {"items": [RosterStudent.model_validate(record).model_copy(update={"has_resume": has_file})
                      for record, has_file in rows[:limit]],
            "departments": sorted({group.department for group in groups if group.department}),
            "graduation_years": sorted({group.graduation_year for group in groups if group.graduation_year}),
            "next_offset": offset + limit if len(rows) > limit else None}


def find_roster_record(db, organization_id, student_id):
    record = db.scalar(select(OrganizationStudent).where(
        OrganizationStudent.organization_id == organization_id,
        or_(OrganizationStudent.id == student_id, OrganizationStudent.user_id == student_id),
    ))
    if record is None:
        raise HTTPException(404, "Student not found in this organization.")
    return record


def get_roster_membership(db, record):
    if record.user_id is None:
        return None
    return db.scalar(select(OrganizationMembership).where(
        OrganizationMembership.organization_id == record.organization_id, OrganizationMembership.user_id == record.user_id,
        OrganizationMembership.role == OrganizationRole.STUDENT,
    ))


@router.get("/organizations/{organization_id}/students/{student_id}", response_model=OrganizationStudentDetails)
def get_student(organization_id: uuid.UUID, student_id: uuid.UUID, db: Database, user: CurrentUser, response: Response):
    require_staff(db, organization_id, user.id, roles=ROSTER_READERS)
    record = find_roster_record(db, organization_id, student_id)
    member = get_roster_membership(db, record)
    resumes = db.scalars(select(ResumeVersion).where(
        *roster_resume_scope(record),
    ).order_by(ResumeVersion.preferred.desc(), ResumeVersion.created_at.desc()).limit(20)).all()
    response.headers["Cache-Control"] = "private, no-store"
    return OrganizationStudentDetails(
        **RosterStudent.model_validate(record).model_copy(update={"has_resume": bool(resumes)}).model_dump(),
        enrolled_at=record.created_at, resumes=resumes,
        **{field: getattr(member, field, None) for field in ("education", "skills", "experience", "professional_url")},
    )


@router.post("/organizations/{organization_id}/students", response_model=RosterStudent, status_code=201)
def create_student(organization_id: uuid.UUID, payload: StudentRecordWrite, db: Database, user: CurrentUser):
    require_staff(db, organization_id, user.id, roles=MEMBERSHIP_MANAGERS, lock=True)
    fields = payload.model_dump()
    fields["email"] = fields["email"].lower()
    if roster_record_for_email(db, organization_id, fields["email"]):
        raise HTTPException(409, "A student with this email is already on the roster.")
    record = OrganizationStudent(id=uuid.uuid4(), organization_id=organization_id, **fields)
    db.add(record)
    record_event(db, organization_id, user.id, "student.record.created", record.id)
    commit(db, "A student with this email or student number is already on the roster.")
    return record


@router.put("/organizations/{organization_id}/students/{student_id}", response_model=RosterStudent)
def update_student(organization_id: uuid.UUID, student_id: uuid.UUID, payload: StudentRecordWrite, db: Database, user: CurrentUser):
    require_staff(db, organization_id, user.id, roles=MEMBERSHIP_MANAGERS, lock=True)
    record = find_roster_record(db, organization_id, student_id)
    fields = payload.model_dump()
    email = fields["email"].lower()
    if record.user_id and record.email.lower() != email:
        raise HTTPException(422, "The email address belongs to the linked account.")
    other = roster_record_for_email(db, organization_id, email)
    if other is not None and other.id != record.id:
        raise HTTPException(409, "A student with this email is already on the roster.")
    fields["email"] = email
    for field, value in fields.items():
        setattr(record, field, value)
    member = get_roster_membership(db, record)
    if member:
        for field in (*ACADEMIC_FIELDS, "active"):
            setattr(member, field, fields[field])
    record_event(db, organization_id, user.id, "student.record.updated", record.id)
    commit(db, "A student with this email or student number is already on the roster.")
    return record



def check_role_write(actor: OrganizationMembership, target_role: OrganizationRole):
    if target_role == OrganizationRole.OWNER:
        raise HTTPException(403, "Owner membership requires a separate ownership transfer.")
    if actor.role != OrganizationRole.OWNER and target_role == OrganizationRole.ADMINISTRATOR:
        raise HTTPException(403, "Only an owner can manage administrator memberships.")


def check_student_fields(role: OrganizationRole, values: dict):
    if role != OrganizationRole.STUDENT and any(values.get(key) is not None for key in STUDENT_RECORD_FIELDS):
        raise HTTPException(422, "Enrollment fields are available for student memberships only.")


STUDENT_RECORD_FIELDS = {"student_number", "department", "display_name", "semester", "year_of_study"}


@router.post("/organizations/{organization_id}/members", response_model=MemberView, status_code=201)
def create_member(organization_id: uuid.UUID, payload: MemberCreate, db: Database, user: CurrentUser):
    actor = require_staff(db, organization_id, user.id, roles=MEMBERSHIP_MANAGERS, lock=True)
    check_role_write(actor, payload.role)
    values = payload.model_dump()
    check_student_fields(payload.role, values)
    target = db.get(User, payload.user_id)
    if target is None:
        raise HTTPException(404, "Account not found.")
    if payload.role == OrganizationRole.STUDENT and target.account_type != "legacy":
        raise HTTPException(422, "Students enroll themselves using the organization’s join code.")
    check_workspace_membership(db, target, organization_id, payload.role)
    member = OrganizationMembership(id=uuid.uuid4(), organization_id=organization_id, **values)
    db.add(member)
    if member.role == OrganizationRole.STUDENT:
        member.active = True
        sync_student_record(db, member, target)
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
        if value is not None or field in STUDENT_RECORD_FIELDS:
            setattr(member, field, value)
    if member.role == OrganizationRole.STUDENT:
        sync_student_record(db, member, db.get(User, member.user_id))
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
    sync_student_record(db, member, user)
    record_event(db, organization_id, user.id, "student.profile.updated", member.id)
    commit(db, "Profile could not be updated.")
    return member
