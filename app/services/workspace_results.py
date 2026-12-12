from sqlalchemy import Numeric, and_, case, func, literal, or_, select

from app.core.enums import InterviewStatus
from app.core.interview_design import RUBRIC_MAX_SCORES
from app.models.campaign import Campaign, CampaignAttempt, Invitation
from app.models.interview_session import InterviewSession
from app.models.organization import OrganizationInvitation, OrganizationStudent
from app.models.report import Report
from app.models.scheduling import ProgramOccurrence
from app.services.billing import now_utc


def admissions(organization_id):
    roster = OrganizationStudent
    return select(
        Invitation.id.label("invitation_id"), Invitation.student_id, roster.id.label("record_id"),
        func.coalesce(roster.display_name, roster.email).label("student_name"), roster.department, roster.graduation_year,
        Campaign.id.label("campaign_id"), Campaign.name.label("program"), Campaign.status.label("program_status"),
        Invitation.expires_at, Invitation.revoked_at, ProgramOccurrence.number.label("round_number"),
        ProgramOccurrence.id.label("occurrence_id"),
    ).select_from(Invitation).join(Campaign, Campaign.id == Invitation.campaign_id).outerjoin(
        ProgramOccurrence, ProgramOccurrence.id == Invitation.occurrence_id,
    ).outerjoin(
        roster, and_(roster.organization_id == organization_id, or_(
            roster.id == Invitation.student_record_id,
            and_(Invitation.student_record_id.is_(None), roster.user_id == Invitation.student_id),
        )),
    ).where(Invitation.organization_id == organization_id)


def attempt_results(organization_id):
    invitation = admissions(organization_id).subquery()
    released = Report.organization_released_at.is_not(None)
    return select(
        invitation, CampaignAttempt.id.label("attempt_id"), CampaignAttempt.attempt_number,
        InterviewSession.id.label("session_id"), InterviewSession.status.label("status"),
        InterviewSession.created_at, InterviewSession.completed_at,
        Report.id.label("report_id"),
        Report.report_json["report_status"].as_string().label("report_status"),
        case((released, Report.overall_score)).label("score"),
        case((released, Report.report_json["competency_coverage"])).label("competencies"),
    ).select_from(invitation).join(CampaignAttempt, CampaignAttempt.invitation_id == invitation.c.invitation_id).join(
        InterviewSession, InterviewSession.id == CampaignAttempt.session_id,
    ).outerjoin(Report, Report.interview_session_id == InterviewSession.id).where(
        InterviewSession.organization_id == organization_id,
    )


def competency_totals(rows):
    return {
        criterion: {
            field: func.coalesce(func.sum(rows.c.competencies[criterion][field].as_integer()), 0)
            for field in ("verified", "gaps")
        }
        for criterion in RUBRIC_MAX_SCORES
    }


def staff_overview(db, organization_id):
    now = now_utc()
    invite = admissions(organization_id).subquery()
    attempts = attempt_results(organization_id).subquery()
    started = select(CampaignAttempt.id).where(CampaignAttempt.invitation_id == invite.c.invitation_id).exists()
    waiting_fields = ("invitation_id", "record_id", "student_name", "campaign_id", "program", "program_status", "expires_at", "round_number")
    legacy = OrganizationInvitation
    awaiting = select(*(invite.c[field] for field in waiting_fields)).where(invite.c.revoked_at.is_(None), ~started).union_all(
        select(legacy.id, OrganizationStudent.id, func.coalesce(OrganizationStudent.display_name, OrganizationStudent.email),
               Campaign.id, Campaign.name,
               Campaign.status, legacy.expires_at, literal(None))
        .select_from(legacy).join(Campaign, Campaign.id == legacy.campaign_id)
        .join(OrganizationStudent, OrganizationStudent.id == legacy.student_record_id)
        .where(legacy.organization_id == organization_id, legacy.round_invitation_id.is_(None),
               legacy.revoked_at.is_(None), legacy.accepted_at.is_(None)),
    ).subquery()
    incomplete_filter = attempts.c.status.in_([
        InterviewStatus.CREATED, InterviewStatus.READY, InterviewStatus.IN_PROGRESS, InterviewStatus.FAILED,
    ])
    pending_evaluation = and_(attempts.c.status == InterviewStatus.COMPLETED,
                              or_(attempts.c.report_id.is_(None), attempts.c.report_status.in_(["PENDING", "PROCESSING"])))
    upcoming = select(
        ProgramOccurrence.id, ProgramOccurrence.campaign_id, ProgramOccurrence.number, ProgramOccurrence.opens_at,
        ProgramOccurrence.closes_at, ProgramOccurrence.timezone, ProgramOccurrence.status,
        ProgramOccurrence.settings["title"].as_string().label("title"),
        Campaign.name.label("program"),
    ).join(Campaign, Campaign.id == ProgramOccurrence.campaign_id).where(
        ProgramOccurrence.organization_id == organization_id, ProgramOccurrence.closes_at > now,
        ProgramOccurrence.status.in_(["scheduled", "blocked", "dispatched"]), Campaign.status == "active",
    )
    dimensions = competency_totals(attempts)
    stats = db.execute(select(
        func.count().filter(attempts.c.status == InterviewStatus.COMPLETED),
        func.count().filter(pending_evaluation), func.avg(attempts.c.score), func.count().filter(incomplete_filter),
        *(expression for fields in dimensions.values() for expression in fields.values()),
    )).one()
    return {
        "active_programs": db.scalar(select(func.count()).select_from(Campaign).where(
            Campaign.organization_id == organization_id, Campaign.status == "active",
        )),
        "upcoming_round_count": db.scalar(select(func.count()).select_from(upcoming.subquery())),
        "pending_invitations": db.scalar(select(func.count()).select_from(awaiting).where(
            awaiting.c.expires_at > now, awaiting.c.program_status == "active",
        )),
        "completed": stats[0], "awaiting_evaluation": stats[1],
        "average_score": round(stats[2], 2) if stats[2] is not None else None,
        "incomplete_count": stats[3],
        "competencies": {name: {"verified": stats[4 + i * 2], "gaps": stats[5 + i * 2]}
                         for i, name in enumerate(dimensions)},
        "rounds": list(db.execute(upcoming.order_by(ProgramOccurrence.opens_at).limit(8)).mappings()),
        "overdue": list(db.execute(select(awaiting).where(awaiting.c.expires_at <= now)
                                   .order_by(awaiting.c.expires_at.desc()).limit(12)).mappings()),
        "incomplete": list(db.execute(select(attempts).where(incomplete_filter)
                                      .order_by(attempts.c.created_at.desc()).limit(12)).mappings()),
    }


def performance_breakdown(db, organization_id, campaign_id):
    attempts = attempt_results(organization_id).subquery()
    scored = select(attempts).where(attempts.c.campaign_id == campaign_id, attempts.c.score.is_not(None)).subquery()

    def group(column):
        return [dict(row) for row in db.execute(select(
            column.label("label"), func.count().label("count"),
            func.avg(scored.c.score).cast(Numeric(5, 2)).label("average_score"),
        ).group_by(column).order_by(column)).mappings()]

    rounds = select(
        scored.c.student_id, scored.c.student_name, scored.c.round_number, scored.c.score,
        func.row_number().over(partition_by=(scored.c.student_id, scored.c.round_number),
                               order_by=(scored.c.attempt_number.desc(), scored.c.attempt_id.desc())).label("position"),
    ).where(scored.c.round_number.is_not(None)).subquery()
    first = select(
        rounds, func.first_value(rounds.c.score).over(partition_by=rounds.c.student_id,
                                                       order_by=rounds.c.round_number).label("first_score"),
        func.row_number().over(partition_by=rounds.c.student_id, order_by=rounds.c.round_number.desc()).label("last_position"),
        func.count().over(partition_by=rounds.c.student_id).label("rounds_scored"),
    ).where(rounds.c.position == 1).subquery()
    comparison = db.execute(select(first.c.student_id, first.c.student_name, first.c.first_score,
                                   first.c.score.label("latest_score"), first.c.rounds_scored)
                            .where(first.c.last_position == 1, first.c.rounds_scored > 1)
                            .order_by(first.c.student_name, first.c.student_id).limit(100)).mappings()
    students = db.execute(select(
        scored.c.student_id, scored.c.student_name, func.count().label("count"),
        func.avg(scored.c.score).cast(Numeric(5, 2)).label("average_score"),
    ).group_by(scored.c.student_id, scored.c.student_name).order_by(scored.c.student_name, scored.c.student_id)
      .limit(100)).mappings()
    return {
        "departments": group(scored.c.department), "rounds": group(scored.c.round_number),
        "students": list(students),
        "comparison": [{**row, "change": round(row["latest_score"] - row["first_score"], 2)} for row in comparison],
    }
