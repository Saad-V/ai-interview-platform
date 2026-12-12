import uuid
from types import SimpleNamespace
from typing import Annotated

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import or_, select

from app.api.v1.organizations import CurrentUser, Database, ROSTER_READERS, commit, record_event, require_staff
from app.api.v1.campaigns import CAMPAIGN_MANAGERS, skills_from_form
from app.core.interview_design import RUBRIC_MAX_SCORES, RUBRIC_VERSION
from app.models.campaign import Cohort, ResumeVersion
from app.models.organization import OrganizationStudent
from app.services.campaigns import keyword_match

router = APIRouter(prefix="/organizations/{organization_id}", tags=["Program planning"])


class CohortDefinition(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    department: Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)] = ""
    graduation_year: int | None = Field(default=None, ge=1900, le=2200)
    semester: int | None = Field(default=None, ge=1, le=20)
    student_ids: list[uuid.UUID] = Field(default_factory=list, max_length=2000)


class Review(BaseModel):
    student_ids: list[uuid.UUID] = Field(default_factory=list, max_length=2000)
    required_skills: str = Field(default="", max_length=2000)
    preferred_skills: str = Field(default="", max_length=2000)
    max_attempts: int = Field(default=1, ge=1, le=10)


def active_roster(db, organization_id):
    return db.scalars(select(OrganizationStudent).where(
        OrganizationStudent.organization_id == organization_id, OrganizationStudent.active.is_(True),
    ).order_by(OrganizationStudent.display_name, OrganizationStudent.email))


def student_view(row):
    return {"id": row.id, "name": row.display_name or row.email, "email": row.email, "department": row.department,
            "graduation_year": row.graduation_year, "semester": row.semester, "student_number": row.student_number}


def cohort_view(row, students):
    definition = row.definition
    explicit = set(definition["student_ids"])
    branch = definition["department"].casefold()
    year, semester = definition["graduation_year"], definition["semester"]
    members = [student.id for student in students if (
        (explicit and str(student.id) in explicit) or
        (not explicit and ((student.department or "").casefold() == branch or not branch)
         and (not year or student.graduation_year == year) and (not semester or student.semester == semester))
    )]
    return {"id": row.id, "name": row.name, "definition": definition, "member_ids": members}


@router.get("/program-planning")
def planning(organization_id: uuid.UUID, db: Database, user: CurrentUser):
    require_staff(db, organization_id, user.id, roles=CAMPAIGN_MANAGERS)
    students = list(active_roster(db, organization_id))
    cohorts = db.scalars(select(Cohort).where(Cohort.organization_id == organization_id).order_by(Cohort.name))
    return {"students": [student_view(student) for student in students], "cohorts": [cohort_view(row, students) for row in cohorts],
            "format": "AI voice interview", "rubric": RUBRIC_MAX_SCORES, "rubric_version": RUBRIC_VERSION}


@router.post("/program-planning/review")
def review(organization_id: uuid.UUID, payload: Review, db: Database, user: CurrentUser):
    require_staff(db, organization_id, user.id, roles=CAMPAIGN_MANAGERS)
    selected = set(payload.student_ids)
    rows = [student for student in active_roster(db, organization_id) if student.id in selected]
    if len(rows) != len(selected):
        raise HTTPException(422, "Some selected students are no longer on the active roster.")
    linked = {row.user_id: row.id for row in rows if row.user_id}
    versions = db.scalars(select(ResumeVersion).where(
        ResumeVersion.organization_id == organization_id, or_(
            ResumeVersion.student_record_id.in_(selected), ResumeVersion.student_id.in_(linked),
        ),
    ).order_by(ResumeVersion.preferred.desc(), ResumeVersion.created_at.desc()))
    by_student = {}
    for version in versions:
        owner = version.student_record_id or linked.get(version.student_id)
        by_student.setdefault(owner, version)
    description = SimpleNamespace(required_skills=skills_from_form(payload.required_skills),
                                  preferred_skills=skills_from_form(payload.preferred_skills))
    checks = []
    for student in rows:
        version = by_student.get(student.id)
        match = keyword_match(version, description) if version and version.extracted_text else None
        checks.append({**student_view(student), "resume": version.filename if version else None,
                       "parsing_status": version.parsing_status if version else None, "match": match})
    return {"students": checks, "estimated_credits": len(rows) * payload.max_attempts}


def save_cohort(organization_id, payload, db, user, cohort_id=None):
    require_staff(db, organization_id, user.id, roles=ROSTER_READERS, lock=True)
    students = list(active_roster(db, organization_id))
    if not set(payload.student_ids).issubset({student.id for student in students}):
        raise HTTPException(422, "Some selected students are unavailable.")
    if cohort_id:
        row = db.scalar(select(Cohort).where(Cohort.organization_id == organization_id, Cohort.id == cohort_id))
        if row is None:
            raise HTTPException(404, "Cohort not found.")
    else:
        row = Cohort(id=uuid.uuid4(), organization_id=organization_id)
        db.add(row)
    row.name = payload.name
    row.definition = payload.model_dump(mode="json", exclude={"name"})
    record_event(db, organization_id, user.id, "cohort.saved", row.id)
    commit(db, "A cohort with this name already exists.")
    return cohort_view(row, students)


@router.post("/cohorts", status_code=201)
def create_cohort(organization_id: uuid.UUID, payload: CohortDefinition, db: Database, user: CurrentUser):
    return save_cohort(organization_id, payload, db, user)


@router.put("/cohorts/{cohort_id}")
def update_cohort(organization_id: uuid.UUID, cohort_id: uuid.UUID, payload: CohortDefinition, db: Database, user: CurrentUser):
    return save_cohort(organization_id, payload, db, user, cohort_id)


@router.delete("/cohorts/{cohort_id}", status_code=204)
def remove_cohort(organization_id: uuid.UUID, cohort_id: uuid.UUID, db: Database, user: CurrentUser):
    require_staff(db, organization_id, user.id, roles=ROSTER_READERS, lock=True)
    row = db.scalar(select(Cohort).where(Cohort.organization_id == organization_id, Cohort.id == cohort_id))
    if row is None:
        raise HTTPException(404, "Cohort not found.")
    db.delete(row)
    record_event(db, organization_id, user.id, "cohort.removed", cohort_id)
    commit(db, "The cohort could not be removed.")
