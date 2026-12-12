import hashlib
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from unicodedata import normalize

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.organization import Organization, OrganizationAuditEvent, OrganizationKind, OrganizationMembership, OrganizationRole, OrganizationStudent
from app.models.user import User


def record_event(db: Session, organization_id: uuid.UUID, actor_id: uuid.UUID, action: str, resource_id: uuid.UUID):
    db.add(OrganizationAuditEvent(
        organization_id=organization_id, actor_user_id=actor_id, action=action, resource_id=resource_id,
    ))


def check_workspace_membership(db: Session, user: User, organization_id: uuid.UUID, role: OrganizationRole):
    # Serialize membership writes for this account across organization boundaries.
    db.execute(select(User.id).where(User.id == user.id).with_for_update()).scalar_one()
    if role == OrganizationRole.STUDENT and user.account_type == "organization":
        raise HTTPException(403, "Use a student account to join an organization.")
    other_workspace = select(OrganizationMembership.id).where(
        OrganizationMembership.user_id == user.id, OrganizationMembership.organization_id != organization_id,
    )
    if role == OrganizationRole.STUDENT:
        other_workspace = other_workspace.where(OrganizationMembership.role != OrganizationRole.STUDENT)
    if db.scalar(other_workspace.limit(1)) is not None:
        raise HTTPException(409, "This account already belongs to another organization workspace.")


def provision_organization(
    db: Session, *, owner_id: uuid.UUID, actor_id: uuid.UUID, name: str, kind: OrganizationKind,
    slug: str | None = None, website: str | None = None, institution_details: str | None = None,
) -> Organization:
    organization_id = uuid.uuid4()
    owner = db.get(User, owner_id)
    if owner is None:
        raise HTTPException(404, "Owner account not found.")
    check_workspace_membership(db, owner, organization_id, OrganizationRole.OWNER)
    self_service = slug is None
    if slug is None:
        ascii_name = normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
        base = re.sub(r"[^a-z0-9]+", "-", ascii_name).strip("-")[:60].rstrip("-") or "organization"
        slug = f"{base}-{organization_id.hex[:12]}"
    organization = Organization(
        id=organization_id, name=name, kind=kind, slug=slug, practice_enabled=self_service,
        website=website, institution_details=institution_details,
    )
    db.add(organization)
    db.flush()
    db.add(OrganizationMembership(organization_id=organization.id, user_id=owner_id, role=OrganizationRole.OWNER))
    record_event(db, organization.id, actor_id, "organization.created", organization.id)
    return organization


def _code_digest(code: str) -> str:
    return hashlib.sha256(code.encode("ascii")).hexdigest()


def issue_student_join_code(organization: Organization) -> str:
    secret = secrets.token_hex(10).upper()
    organization.student_join_code_digest = _code_digest(secret)
    organization.student_join_code_expires_at = datetime.now(timezone.utc) + timedelta(days=30)
    return "-".join(secret[index:index + 5] for index in range(0, len(secret), 5))


ACADEMIC_FIELDS = ("display_name", "student_number", "department", "semester", "year_of_study")


def roster_record_for_email(db: Session, organization_id, email: str):
    return db.scalar(select(OrganizationStudent).where(
        OrganizationStudent.organization_id == organization_id,
        func.lower(OrganizationStudent.email) == email.lower(),
    ))


def sync_student_record(db: Session, member: OrganizationMembership, user: User):
    record = roster_record_for_email(db, member.organization_id, user.email)
    if record is None:
        record = OrganizationStudent(id=member.id, organization_id=member.organization_id, email=user.email, source="legacy")
        db.add(record)
    elif record.user_id != user.id:
        raise HTTPException(409, "This roster entry must be linked through a verified invitation.")
    record.user_id, record.active = user.id, member.active
    for field in ACADEMIC_FIELDS:
        setattr(record, field, getattr(member, field))
    return record


def join_student_workspace(db: Session, user: User, code: str) -> Organization:
    if user.account_type == "organization":
        raise HTTPException(403, "Use a student account to join an organization.")
    normalized = code.replace("-", "").replace(" ", "").upper()
    if not re.fullmatch(r"[0-9A-F]{20}", normalized):
        raise HTTPException(422, "Enter the join code shared by your organization.")
    organization = db.scalar(select(Organization).where(
        Organization.student_join_code_digest == _code_digest(normalized),
        Organization.student_join_code_expires_at > datetime.now(timezone.utc),
        Organization.active.is_(True),
    ).with_for_update())
    if organization is None:
        raise HTTPException(404, "This join code is invalid or expired. Ask your organization for a current code.")
    membership = db.scalar(select(OrganizationMembership).where(
        OrganizationMembership.organization_id == organization.id, OrganizationMembership.user_id == user.id,
    ))
    if membership is not None:
        if membership.role != OrganizationRole.STUDENT or not membership.active:
            raise HTTPException(409, "This account already has a different or inactive membership. Contact your organization.")
        return organization
    check_workspace_membership(db, user, organization.id, OrganizationRole.STUDENT)
    membership = OrganizationMembership(
        id=uuid.uuid4(), organization_id=organization.id, user_id=user.id,
        role=OrganizationRole.STUDENT, display_name=user.display_name, active=True,
    )
    db.add(membership)
    sync_student_record(db, membership, user)
    record_event(db, organization.id, user.id, "membership.joined_by_code", membership.id)
    return organization
