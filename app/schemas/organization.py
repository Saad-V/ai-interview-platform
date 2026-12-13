import uuid
from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, EmailStr, Field, HttpUrl, StringConstraints, field_validator

from app.models.organization import OrganizationKind, OrganizationRole

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
Slug = Annotated[str, StringConstraints(min_length=2, max_length=80, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")]
JoinCode = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)]
StudentNumber = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Department = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
StudentName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Semester = Annotated[int, Field(ge=1, le=20)]
YearOfStudy = Annotated[int, Field(ge=1, le=10)]


def limit_website(value: HttpUrl) -> HttpUrl:
    if len(str(value)) > 500:
        raise ValueError("Website URL must be at most 500 characters.")
    return value


Website = Annotated[HttpUrl, AfterValidator(limit_website)]


class OrganizationCreate(BaseModel):
    slug: Slug
    name: Name
    kind: OrganizationKind
    owner_user_id: uuid.UUID


class OrganizationUpdate(BaseModel):
    name: Name | None = None
    kind: OrganizationKind | None = None
    active: bool | None = None
    practice_enabled: bool | None = None


class OrganizationView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    slug: str
    name: str
    kind: OrganizationKind
    active: bool
    practice_enabled: bool
    website: str | None = None
    institution_details: str | None = None


class OrganizationSettings(BaseModel):
    name: Name
    website: Website | None = None
    institution_details: str | None = Field(default=None, max_length=2000)


class StaffInvitationCreate(BaseModel):
    email: EmailStr
    role: OrganizationRole


class WorkspaceView(OrganizationView):
    role: OrganizationRole
    can_manage_members: bool


class PlatformOrganizationView(OrganizationView):
    deleted_at: datetime | None = None


class PlatformOrganizationDirectoryEntry(PlatformOrganizationView):
    created_at: datetime
    owner_emails: list[str]
    active_student_count: int


class WorkspaceAccess(BaseModel):
    user_id: uuid.UUID
    platform_admin: bool
    can_start_personal_interview: bool
    organizations: list[WorkspaceView]


class OrganizationJoin(BaseModel):
    code: JoinCode


class JoinCodeStatus(BaseModel):
    expires_at: datetime | None = None


class IssuedJoinCode(JoinCodeStatus):
    code: str


class MemberCreate(BaseModel):
    user_id: uuid.UUID
    role: OrganizationRole
    student_number: StudentNumber | None = None
    department: Department | None = None


class MemberUpdate(BaseModel):
    role: OrganizationRole | None = None
    active: bool | None = None
    student_number: StudentNumber | None = None
    department: Department | None = None
    display_name: StudentName | None = None
    semester: Semester | None = None
    year_of_study: YearOfStudy | None = None


class MemberView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: uuid.UUID
    role: OrganizationRole
    active: bool
    student_number: str | None
    department: str | None
    display_name: str | None


class ProfileUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: StudentName | None = None
    skills: str | None = Field(default=None, max_length=1000)
    professional_url: HttpUrl | None = None
    education: str | None = Field(default=None, max_length=1200)
    experience: str | None = Field(default=None, max_length=2000)

    @field_validator("professional_url")
    @classmethod
    def limit_professional_url(cls, value: HttpUrl | None) -> HttpUrl | None:
        if value is not None and len(str(value)) > 500:
            raise ValueError("Professional URL must be at most 500 characters.")
        return value


class StudentProfile(MemberView):
    semester: int | None = None
    year_of_study: int | None = None
    skills: str | None
    professional_url: str | None
    education: str | None
    experience: str | None


class RosterStudent(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID | None
    email: EmailStr
    display_name: str | None
    student_number: str | None
    department: str | None
    semester: int | None = None
    year_of_study: int | None = None
    graduation_year: int | None = None
    active: bool
    source: str
    has_resume: bool = False


class PlatformStudentEntry(RosterStudent):
    organization_name: str
    created_at: datetime


class StudentRecordWrite(BaseModel):
    email: EmailStr
    display_name: StudentName
    student_number: StudentNumber | None = None
    department: Department | None = None
    semester: Semester | None = None
    year_of_study: YearOfStudy | None = None
    graduation_year: int | None = Field(default=None, ge=1900, le=2200)
    active: bool = True


class StudentRosterPage(BaseModel):
    items: list[RosterStudent]
    next_offset: int | None = None
    departments: list[str] = Field(default_factory=list)
    graduation_years: list[int] = Field(default_factory=list)


class OrganizationStudentDetails(RosterStudent):
    enrolled_at: datetime
    skills: str | None = None
    professional_url: str | None = None
    education: str | None = None
    experience: str | None = None
    resumes: list["RosterResume"] = Field(default_factory=list)


class RosterResume(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    filename: str
    preferred: bool
    parsing_status: str


class InterviewCounts(BaseModel):
    interviews: int
    completed_interviews: int


class OrganizationDashboard(InterviewCounts):
    active_students: int
    total_students: int


class PlatformDashboard(OrganizationDashboard):
    organizations: int
    active_organizations: int


class StudentDashboard(InterviewCounts):
    profile: StudentProfile


class StudentResume(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    interview_session_id: uuid.UUID
    original_filename: str


class SupportGrantCreate(BaseModel):
    administrator_user_id: uuid.UUID
    purpose: Annotated[str, StringConstraints(strip_whitespace=True, min_length=8, max_length=240)]
    duration_minutes: int = Field(default=60, ge=5, le=240)


class SupportGrantView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    resume_id: uuid.UUID
    administrator_user_id: uuid.UUID
    purpose: str
    expires_at: datetime
    revoked_at: datetime | None
