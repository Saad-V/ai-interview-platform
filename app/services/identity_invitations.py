import uuid
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import select, update

from app.core.security import hash_password
from app.models.campaign import Campaign, Invitation, ResumeVersion
from app.models.organization import Organization, OrganizationInvitation, OrganizationMembership, OrganizationRole, OrganizationStudent
from app.models.user import User
from app.repositories.user_repository import UserRepository
from app.services.billing import aware, now_utc, organization_lock
from app.services.integration_secrets import decrypt, digest, encrypt, opaque_token
from app.services.organization_onboarding import ACADEMIC_FIELDS, check_workspace_membership, provision_organization, record_event
from app.services.program_rounds import validate_round_invitation

users = UserRepository()


def renew_invitation(invitation, days=7):
    token = opaque_token()
    invitation.encrypted_token = encrypt(token)
    now = now_utc()
    invitation.token_digest, invitation.expires_at = digest(token), now + timedelta(days=days)
    invitation.status, invitation.due_at = "queued", now
    invitation.attempts, invitation.claimed_at, invitation.provider_message_id = 0, None, None


def valid_invitation(db, token, *, lock=False):
    query = select(OrganizationInvitation).where(
        OrganizationInvitation.token_digest == digest(token),
        OrganizationInvitation.revoked_at.is_(None),
        OrganizationInvitation.expires_at > now_utc(),
    )
    invitation = db.scalar(query)
    if invitation is not None and lock:
        if invitation.organization_id:
            organization_lock(db, invitation.organization_id)
        invitation = db.scalar(query.with_for_update().execution_options(populate_existing=True))
    if not invitation or (invitation.accepted_at and (not invitation.campaign_id or invitation.round_invitation_id)):
        raise HTTPException(404, "This link is invalid, expired, or already used.")
    if invitation.organization_id and not db.get(Organization, invitation.organization_id).active:
        raise HTTPException(404, "This organization is unavailable.")
    if invitation.round_invitation_id:
        admission = db.get(Invitation, invitation.round_invitation_id)
        _, _, record, _ = validate_round_invitation(db, admission, now_utc())
        if record.email.lower() != invitation.email.lower():
            raise HTTPException(404, "This verification link is no longer available.")
    return invitation


def invite_student(db, record, campaign, inviter, days):
    invitation = db.scalar(select(OrganizationInvitation).where(
        OrganizationInvitation.campaign_id == campaign.id,
        OrganizationInvitation.round_invitation_id.is_(None),
        OrganizationInvitation.student_record_id == record.id,
        OrganizationInvitation.revoked_at.is_(None),
        OrganizationInvitation.accepted_at.is_(None),
    ).order_by(OrganizationInvitation.created_at.desc()).limit(1))
    if invitation is not None and invitation.email == record.email and aware(invitation.expires_at) > now_utc():
        return False
    if invitation is None:
        invitation = OrganizationInvitation(
            organization_id=record.organization_id, email=record.email, role=OrganizationRole.STUDENT,
            invited_by=inviter, student_record_id=record.id, campaign_id=campaign.id,
        )
        db.add(invitation)
    else:
        invitation.email = record.email
    renew_invitation(invitation, days)
    return True


def accept_invitation(db, token, password, signed_in):
    invitation = valid_invitation(db, token, lock=True)
    admission = db.get(Invitation, invitation.round_invitation_id) if invitation.round_invitation_id else None
    account = users.get_by_email(db, invitation.email)
    if signed_in and signed_in.email.lower() != invitation.email.lower():
        raise HTTPException(403, "Sign in using the email address that received this link.")
    if account and not signed_in and not admission:
        raise HTTPException(409, "Sign in to the existing account before accepting this link.")
    if invitation.registration and account:
        raise HTTPException(409, "An account with this email already exists.")
    if invitation.accepted_at:
        return signed_in, "/invite", True, None
    if account is None:
        if not password and not admission:
            raise HTTPException(422, "Choose a password for your account.")
        account = users.create(
            db, email=invitation.email, hashed_password=hash_password(password or opaque_token()),
            account_type="student" if invitation.role == OrganizationRole.STUDENT else "organization",
        )
    if invitation.registration:
        organization = provision_organization(db, owner_id=account.id, actor_id=account.id, **invitation.registration)
        invitation.organization_id = organization.id
    else:
        organization = db.get(Organization, invitation.organization_id)
        member = db.scalar(select(OrganizationMembership).where(
            OrganizationMembership.organization_id == organization.id, OrganizationMembership.user_id == account.id,
        ))
        if member is None:
            check_workspace_membership(db, account, organization.id, invitation.role)
        if invitation.role == OrganizationRole.STUDENT:
            record = db.get(OrganizationStudent, invitation.student_record_id)
            campaign = db.get(Campaign, invitation.campaign_id)
            if (
                not record or not record.active or record.organization_id != organization.id
                or record.email.lower() != invitation.email.lower() or record.user_id not in {None, account.id}
                or not campaign or campaign.organization_id != organization.id or campaign.status != "active"
                or (member and (not member.active or member.role != OrganizationRole.STUDENT))
            ):
                raise HTTPException(409, "This interview invitation is no longer available.")
            if member is None:
                account.display_name = account.display_name or record.display_name
                member = OrganizationMembership(
                    organization_id=organization.id, user_id=account.id, role=OrganizationRole.STUDENT, active=True,
                    **{field: getattr(record, field) for field in ACADEMIC_FIELDS},
                )
                db.add(member)
                db.flush()
            record.user_id = account.id
            db.execute(update(ResumeVersion).where(
                ResumeVersion.organization_id == organization.id, ResumeVersion.student_record_id == record.id,
                ResumeVersion.student_id.is_(None),
            ).values(student_id=account.id))
            record_event(db, organization.id, account.id, "student.invitation.accepted", record.id)
            if admission:
                admission.student_id = account.id
                db.execute(update(OrganizationInvitation).where(
                    OrganizationInvitation.round_invitation_id == admission.id, OrganizationInvitation.id != invitation.id,
                    OrganizationInvitation.accepted_at.is_(None), OrganizationInvitation.revoked_at.is_(None),
                ).values(revoked_at=now_utc(), encrypted_token=None))
            else:
                prior = db.scalar(select(Invitation).where(
                    Invitation.campaign_id == campaign.id, Invitation.student_id == account.id, Invitation.occurrence_id.is_(None),
                ))
                if prior is None:
                    db.add(Invitation(
                        id=uuid.uuid4(), organization_id=organization.id, campaign_id=campaign.id, student_id=account.id,
                        token_digest=invitation.token_digest, expires_at=invitation.expires_at, revision=1,
                    ))
                elif prior.revoked_at or aware(prior.expires_at) <= now_utc():
                    raise HTTPException(409, "Ask your organization to resend your interview invitation.")
                else:
                    raise HTTPException(409, "Open the interview invitation previously emailed to this address.")
        elif member:
            if not member.active or member.role != invitation.role:
                raise HTTPException(409, "This account already has a different or inactive organization role.")
        else:
            db.add(OrganizationMembership(
                organization_id=organization.id, user_id=account.id, role=invitation.role, active=True,
            ))
            record_event(db, organization.id, account.id, "staff.invitation.accepted", invitation.id)
    invitation.accepted_at, invitation.encrypted_token = now_utc(), None
    is_student = invitation.role == OrganizationRole.STUDENT
    return account, "/invite" if is_student else f"/organization/{organization.slug}", is_student, (
        decrypt(admission.encrypted_token) if admission else None
    )
