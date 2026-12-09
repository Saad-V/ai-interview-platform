import uuid
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel
from sqlalchemy import and_, func, select

from app.api.v1.campaigns import CAMPAIGN_MANAGERS, get_campaign
from app.api.v1.organizations import CurrentUser, Database, record_event, require_staff
from app.core.interview_design import RUBRIC_MAX_SCORES
from app.models.campaign import CampaignAttempt, Invitation
from app.models.interview_session import InterviewSession
from app.models.report import Report
from app.schemas.report import InterviewReportResponse
from app.services.organization_access import MEMBERSHIP_MANAGERS, require_student_workspace

router = APIRouter(tags=["Interview outcomes"])


class OrganizationRelease(BaseModel):
    released: bool


def campaign_attempts(organization_id, campaign_id):
    return (
        select(CampaignAttempt, InterviewSession, Report)
        .join(Invitation, and_(
            Invitation.id == CampaignAttempt.invitation_id,
            Invitation.organization_id == CampaignAttempt.organization_id,
        ))
        .join(InterviewSession, and_(
            InterviewSession.id == CampaignAttempt.session_id,
            InterviewSession.organization_id == CampaignAttempt.organization_id,
            InterviewSession.user_id == CampaignAttempt.student_id,
        ))
        .outerjoin(Report, Report.interview_session_id == InterviewSession.id)
        .where(Invitation.campaign_id == campaign_id, CampaignAttempt.organization_id == organization_id)
    )


def attempt_metadata(attempt, session, report):
    return {
        "attempt_id": attempt.id, "session_id": session.id, "student_id": attempt.student_id,
        "resume_version_id": attempt.resume_version_id, "attempt_number": attempt.attempt_number,
        "interview_status": session.status, "completed_at": session.completed_at,
        "report_status": (report.report_json or {}).get("report_status") if report else None,
        "organization_released_at": report.organization_released_at if report else None,
        "shareable": bool(report and (report.report_json or {}).get("findings")),
    }


@router.get("/organizations/{organization_id}/campaigns/{campaign_id}/outcomes")
def outcomes(
    organization_id: uuid.UUID, campaign_id: uuid.UUID, db: Database, user: CurrentUser, response: Response,
    limit: Annotated[int, Query(ge=1, le=100)] = 30, offset: Annotated[int, Query(ge=0)] = 0,
):
    response.headers["Cache-Control"] = "private, no-store"
    staff = require_staff(db, organization_id, user.id, roles=CAMPAIGN_MANAGERS)
    get_campaign(db, organization_id, campaign_id)
    statement = campaign_attempts(organization_id, campaign_id)
    competency = Report.report_json["competency_coverage"]
    dimensions = [
        func.coalesce(func.sum(competency[key][metric].as_integer()).filter(
            Report.organization_released_at.is_not(None),
        ), 0)
        for key in RUBRIC_MAX_SCORES for metric in ("verified", "gaps")
    ]
    summary = db.execute(statement.with_only_columns(
        func.count(), func.count(InterviewSession.completed_at).filter(InterviewSession.status == "COMPLETED"),
        func.count(Report.organization_released_at),
        func.count(Report.overall_score).filter(Report.organization_released_at.is_not(None)),
        func.avg(Report.overall_score).filter(Report.organization_released_at.is_not(None)),
        *dimensions,
    )).one()
    invited = db.scalar(select(func.count()).select_from(Invitation).where(
        Invitation.organization_id == organization_id, Invitation.campaign_id == campaign_id, Invitation.revoked_at.is_(None),
    ))
    rows = db.execute(statement.order_by(CampaignAttempt.created_at.desc(), CampaignAttempt.id.desc()).offset(offset).limit(limit + 1)).all()
    return {
        "invited": invited, "attempts": summary[0], "completed": summary[1], "released": summary[2],
        "scored": summary[3], "average_score": round(summary[4], 2) if summary[4] is not None else None,
        "competencies": {
            key: {"verified": summary[5 + index * 2], "gaps": summary[6 + index * 2]}
            for index, key in enumerate(RUBRIC_MAX_SCORES)
        },
        "can_release": staff.role in MEMBERSHIP_MANAGERS,
        "items": [attempt_metadata(*row) for row in rows[:limit]],
        "next_offset": offset + limit if len(rows) > limit else None,
    }


@router.get("/organizations/{organization_id}/campaigns/{campaign_id}/outcomes/{attempt_id}")
def organization_report(
    organization_id: uuid.UUID, campaign_id: uuid.UUID, attempt_id: uuid.UUID,
    db: Database, user: CurrentUser, response: Response,
):
    response.headers["Cache-Control"] = "private, no-store"
    require_staff(db, organization_id, user.id, roles=CAMPAIGN_MANAGERS)
    row = db.execute(campaign_attempts(organization_id, campaign_id).where(
        CampaignAttempt.id == attempt_id, Report.organization_released_at.is_not(None),
    )).first()
    if row is None:
        raise HTTPException(404, "Released report not found.")
    attempt, session, report = row
    record_event(db, organization_id, user.id, "report.viewed", report.id)
    db.commit()
    return {**attempt_metadata(attempt, session, report), "report": InterviewReportResponse.model_validate(report.report_json)}


@router.put("/organizations/{organization_id}/campaigns/{campaign_id}/outcomes/{attempt_id}/release")
def update_report_release(
    organization_id: uuid.UUID, campaign_id: uuid.UUID, attempt_id: uuid.UUID,
    payload: OrganizationRelease, db: Database, user: CurrentUser,
):
    require_staff(db, organization_id, user.id, roles=MEMBERSHIP_MANAGERS, lock=True)
    session_id = db.scalar(campaign_attempts(organization_id, campaign_id).with_only_columns(
        InterviewSession.id,
    ).where(CampaignAttempt.id == attempt_id))
    report = db.scalar(select(Report).where(Report.interview_session_id == session_id).with_for_update()) if session_id else None
    if report is None:
        raise HTTPException(404, "Attempt report not found.")
    if payload.released and not (report.report_json or {}).get("findings"):
        raise HTTPException(409, "Only reports with verified transcript evidence can be shared.")
    if payload.released != (report.organization_released_at is not None):
        report.organization_released_at = datetime.now(timezone.utc) if payload.released else None
        record_event(db, organization_id, user.id, "report.released" if payload.released else "report.withdrawn", report.id)
        db.commit()
    return {"organization_released_at": report.organization_released_at}


@router.get("/student/organizations/{organization_id}/performance")
def student_performance(organization_id: uuid.UUID, db: Database, user: CurrentUser, response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    require_student_workspace(db, organization_id, user.id)
    rows = db.execute(select(
        InterviewSession.id, InterviewSession.completed_at, InterviewSession.difficulty,
        Report.overall_score, CampaignAttempt.resume_version_id,
    ).join(Report, Report.interview_session_id == InterviewSession.id).outerjoin(
        CampaignAttempt, and_(CampaignAttempt.session_id == InterviewSession.id, CampaignAttempt.organization_id == organization_id),
    ).where(
        InterviewSession.organization_id == organization_id, InterviewSession.user_id == user.id,
        Report.overall_score.is_not(None), Report.report_json["narrative_source"].as_string() == "VERIFIED_RUBRIC",
    ).order_by(InterviewSession.completed_at.desc(), InterviewSession.id.desc()).limit(20))
    return [dict(row._mapping) for row in rows]
