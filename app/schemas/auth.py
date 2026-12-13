import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.models.organization import OrganizationKind, OrganizationRole
from app.schemas.organization import JoinCode, Name, StudentName, Website


class UserCreate(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class StudentRegistration(UserCreate):
    display_name: StudentName | None = None
    join_code: JoinCode | None = None


class OrganizationSignup(BaseModel):
    email: EmailStr
    organization_name: Name
    organization_kind: OrganizationKind
    website: Website | None = None
    institution_details: str | None = Field(default=None, max_length=2000)


class InvitationToken(BaseModel):
    token: str = Field(min_length=40, max_length=100)


class InvitationAcceptance(InvitationToken):
    password: str | None = Field(default=None, min_length=8, max_length=128)


class UserResponse(BaseModel):
    id: uuid.UUID
    email: EmailStr
    account_type: Literal["legacy", "student", "organization"] = "legacy"

    model_config = ConfigDict(from_attributes=True)


class AccountWorkspace(BaseModel):
    id: uuid.UUID
    name: str
    role: OrganizationRole


class PlatformAccountEntry(UserResponse):
    display_name: str | None
    created_at: datetime
    workspaces: list[AccountWorkspace]


class AuthResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserResponse
    workspace_slug: str | None = None


class InvitationAuthResponse(AuthResponse):
    destination: str
    interview_invitation: bool = False
    interview_token: str | None = None
