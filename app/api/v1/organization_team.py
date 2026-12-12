import uuid

from fastapi import APIRouter, HTTPException, Response
from sqlalchemy import func, select

from app.api.v1.integrations import email_origin
from app.api.v1.organizations import CurrentUser, Database, check_role_write, commit, require_staff
from app.models.campaign import Campaign
from app.models.commerce import BillingPolicy
from app.models.organization import Organization, OrganizationInvitation, OrganizationMembership, OrganizationRole, OrganizationStudent
from app.models.user import User
from app.schemas.organization import OrganizationSettings, OrganizationView, StaffInvitationCreate
from app.services.billing import aware, now_utc
from app.services.identity_invitations import renew_invitation
from app.services.organization_access import MEMBERSHIP_MANAGERS
from app.services.organization_onboarding import check_workspace_membership, record_event

router = APIRouter(tags=["Organization onboarding"])


def pending_staff(organization_id):
    return select(OrganizationInvitation).where(
        OrganizationInvitation.organization_id == organization_id,
        OrganizationInvitation.campaign_id.is_(None),
        OrganizationInvitation.role != OrganizationRole.OWNER,
    )


def invitation_view(row):
    return {
        "id": row.id, "email": row.email, "role": row.role, "expires_at": row.expires_at, "delivery": row.status,
        "state": "accepted" if row.accepted_at else "revoked" if row.revoked_at else
            "expired" if aware(row.expires_at) <= now_utc() else "pending",
    }


@router.get("/organizations/{organization_id}/onboarding")
def setup_progress(organization_id: uuid.UUID, db: Database, user: CurrentUser):
    require_staff(db, organization_id, user.id)
    return {
        "roster": db.scalar(select(OrganizationStudent.id).where(
            OrganizationStudent.organization_id == organization_id,
        ).limit(1)) is not None,
        "team": db.scalar(select(OrganizationMembership.id).where(
            OrganizationMembership.organization_id == organization_id, OrganizationMembership.active.is_(True),
            OrganizationMembership.role.not_in((OrganizationRole.OWNER, OrganizationRole.STUDENT)),
        ).limit(1)) is not None or db.scalar(pending_staff(organization_id).where(
            OrganizationInvitation.revoked_at.is_(None), OrganizationInvitation.expires_at > now_utc(),
        ).limit(1)) is not None,
        "billing": db.scalar(select(BillingPolicy.id).where(BillingPolicy.organization_id == organization_id)) is not None,
        "program": db.scalar(select(Campaign.id).where(Campaign.organization_id == organization_id).limit(1)) is not None,
    }


@router.get("/organizations/{organization_id}/team")
def list_team(organization_id: uuid.UUID, db: Database, user: CurrentUser, response: Response):
    require_staff(db, organization_id, user.id, roles=MEMBERSHIP_MANAGERS)
    response.headers["Cache-Control"] = "private, no-store"
    member = OrganizationMembership
    rows = db.execute(select(member.user_id, member.role, member.active, User.email, User.display_name)
        .join(User, User.id == member.user_id).where(
            member.organization_id == organization_id, member.role != OrganizationRole.STUDENT,
        ).order_by(User.email)).mappings().all()
    invitations = db.scalars(pending_staff(organization_id).order_by(OrganizationInvitation.created_at.desc())).all()
    return {"members": rows, "invitations": [invitation_view(row) for row in invitations], "email_configured": email_origin() is not None}


@router.post("/organizations/{organization_id}/team/invitations", status_code=201)
def create_invitation(organization_id: uuid.UUID, payload: StaffInvitationCreate, db: Database, user: CurrentUser):
    actor = require_staff(db, organization_id, user.id, roles=MEMBERSHIP_MANAGERS, lock=True)
    if payload.role == OrganizationRole.STUDENT:
        raise HTTPException(422, "Use the student roster for student invitations.")
    check_role_write(actor, payload.role)
    email = str(payload.email).lower()
    target = db.scalar(select(User).where(func.lower(User.email) == email))
    if target is not None:
        check_workspace_membership(db, target, organization_id, payload.role)
    member = db.scalar(select(OrganizationMembership.id).join(User, User.id == OrganizationMembership.user_id).where(
        OrganizationMembership.organization_id == organization_id, func.lower(User.email) == email,
    ))
    if member:
        raise HTTPException(409, "This email already belongs to a member of the organization.")
    if db.scalar(pending_staff(organization_id).where(
        OrganizationInvitation.email == email, OrganizationInvitation.revoked_at.is_(None),
        OrganizationInvitation.accepted_at.is_(None),
    ).limit(1)):
        raise HTTPException(409, "An invitation already exists. Resend or revoke it from the team page.")
    invite = OrganizationInvitation(
        id=uuid.uuid4(), organization_id=organization_id, invited_by=user.id, email=email, role=payload.role,
    )
    renew_invitation(invite)
    db.add(invite)
    record_event(db, organization_id, user.id, "staff.invitation.created", invite.id)
    commit(db, "The invitation could not be saved.")
    return invitation_view(invite)


@router.post("/organizations/{organization_id}/team/invitations/{invitation_id}/{action}")
def change_invitation(organization_id: uuid.UUID, invitation_id: uuid.UUID, action: str, db: Database, user: CurrentUser):
    actor = require_staff(db, organization_id, user.id, roles=MEMBERSHIP_MANAGERS, lock=True)
    row = db.scalar(pending_staff(organization_id).where(
        OrganizationInvitation.id == invitation_id,
    ).with_for_update())
    if row is None:
        raise HTTPException(404, "Invitation not found.")
    if row.accepted_at or row.revoked_at:
        raise HTTPException(409, "This invitation is already closed.")
    check_role_write(actor, OrganizationRole(row.role))
    if action == "resend":
        if row.status == "sending":
            raise HTTPException(409, "Email delivery is in progress. Try again shortly.")
        renew_invitation(row)
    elif action == "revoke":
        row.revoked_at, row.encrypted_token, row.status = now_utc(), None, "cancelled"
    else:
        raise HTTPException(404, "Invitation action not found.")
    record_event(db, organization_id, user.id, f"staff.invitation.{action}", row.id)
    commit(db, "The invitation could not be updated.")
    return invitation_view(row)


@router.put("/organizations/{organization_id}/settings", response_model=OrganizationView)
def update_settings(organization_id: uuid.UUID, payload: OrganizationSettings, db: Database, user: CurrentUser):
    require_staff(db, organization_id, user.id, roles={OrganizationRole.OWNER}, lock=True)
    organization = db.get(Organization, organization_id)
    organization.name = payload.name
    organization.website = str(payload.website) if payload.website else None
    organization.institution_details = (payload.institution_details or "").strip() or None
    record_event(db, organization_id, user.id, "organization.settings.updated", organization.id)
    commit(db, "Settings could not be saved.")
    return organization
