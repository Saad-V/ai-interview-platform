import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.enums import InterviewStatus
from app.models.campaign import CampaignAttempt
from app.models.conversation_turn import ConversationTurn
from app.models.evaluation_job import EvaluationJob
from app.models.interview_blueprint import InterviewBlueprint
from app.models.interview_session import InterviewSession
from app.models.report import Report
from app.repositories.evaluation_job_repository import evaluation_job_repository as queue
from app.repositories.interview_runtime_repository import InterviewRuntimeRepository
from app.schemas.report import ReportCreate
from app.services.answer_evaluation_service import evaluate_answer
from app.workers.evaluation_worker import EvaluationWorker, project_terminal_failure
from test_evaluation_worker import _blueprint, _evaluation
from test_organization_workspaces import create_session, workspace_engine, workspaces  # noqa: F401
from test_phase3_workflows import commerce, configure_policy, make_campaign, upload_version  # noqa: F401


def queue_completed_attempt(engine, session_id):
    with Session(engine) as db:
        session = db.get(InterviewSession, session_id)
        session.status = InterviewStatus.IN_PROGRESS
        db.add(InterviewBlueprint(interview_session_id=session_id, model_used="fixture", blueprint_json=_blueprint()))
        db.commit()
        assert InterviewRuntimeRepository().persist_answer_transition(
            db, interview_session_id=session_id, expected_version=0, next_state={"version": 1},
            turn_number=1, completed=True,
            exchange_json={
                "question_id": "TECHNICAL-01", "question": "Explain interrupts.",
                "candidate_answer": "An ISR runs.\nInterrupt priority determines preemption.",
                "expected_topics": ["interrupt priority", "latency"],
            },
            report=ReportCreate(interview_session_id=session_id, report_json={"report_status": "PENDING"}),
        )


@pytest.mark.parametrize("quote,verified,overall", [
    ("AN ISR RUNS … interrupt priority", 4, 70),
    ("An invented technical sentence.", 0, None),
])
def test_evaluation_to_student_and_audited_campaign_release(commerce, monkeypatch, quote, verified, overall):
    request, ids, a, b, engine = commerce
    configure_policy(request, a, mode="payg", monthly_limit_paise=1000, hold_paise=600)
    base, token = make_campaign(request, ids, a, engine)
    version = upload_version(request, a, "student_a", "candidate.txt", b"I built Python systems.")
    started = request("POST", "/student/invitations/start", "student_a", json={
        "token": token, "resume_version_id": version["id"], "request_id": str(uuid.uuid4()), "consent": True,
    })
    assert started.status_code == 200, started.text
    session_id = uuid.UUID(started.json()["session_id"])
    queue_completed_attempt(engine, session_id)
    monkeypatch.setattr("app.services.answer_evaluation_service.generate_structured_output", lambda **_: _evaluation(quote))
    worker = EvaluationWorker(sessionmaker(engine), evaluator=evaluate_answer)
    assert worker.process_one() and worker.process_one() and not worker.process_one()

    report_path = f"/interview-sessions/{session_id}/report"
    assert request("GET", report_path, "other_student_a").status_code == 404
    assert request("GET", report_path, "owner_a").status_code == 404
    result = request("GET", report_path, "student_a")
    assert result.status_code == 200, result.text
    report = result.json()
    assert report["evidence_coverage"] == {"verified": verified, "total": 4}
    assert report["overall_score"] == overall
    history = request("GET", f"/interview-sessions/{session_id}/turns", "student_a").json()
    assert history[0]["evaluation"]["criteria"][0]["awarded_score"] == (3 if verified else None)
    assert "An invented" not in str(history)
    for finding in report["findings"]:
        for span in finding["spans"]:
            assert history[0]["candidate_answer"][span["start"]:span["end"]] == span["quote"]
    trend = request("GET", f"/student/organizations/{a}/performance", "student_a").json()
    assert [row["resume_version_id"] for row in trend] == ([version["id"]] if verified else [])
    assert request("GET", f"/student/organizations/{b}/performance", "student_a").json() == []
    assert request("GET", f"/student/organizations/{a}/performance", "owner_a").status_code == 404

    with Session(engine) as db:
        attempt_id = db.scalar(select(CampaignAttempt.id).where(CampaignAttempt.session_id == session_id))
    outcomes = base + "/outcomes"
    detail = f"{outcomes}/{attempt_id}"
    release = detail + "/release"
    assert request("GET", detail, "interviewer").status_code == 404
    assert request("PUT", release, "coordinator", json={"released": True}).status_code == 403
    assert request("PUT", release, "owner_b", json={"released": True}).status_code == 404
    assert request("GET", detail, "platform").status_code == 404
    assert request("GET", outcomes, "owner_a").json()["items"][0]["shareable"] == bool(verified)
    shared = request("PUT", release, "owner_a", json={"released": True})
    assert shared.status_code == (200 if verified else 409), shared.text
    if verified:
        viewed = request("GET", detail, "interviewer")
        assert viewed.status_code == 200, viewed.text
        assert viewed.json()["resume_version_id"] == version["id"]
        assert request("GET", detail, "viewer").status_code == 403
        analytics = request("GET", outcomes, "owner_a").json()
        assert analytics["scored"] == 1 and analytics["average_score"] == 70
        assert analytics["competencies"]["COVERAGE"] == {"verified": 1, "gaps": 1}
        assert request("PUT", release, "administrator", json={"released": False}).status_code == 200
        assert request("GET", detail, "interviewer").status_code == 404
        assert request("GET", report_path, "student_a").json()["overall_score"] == 70


def test_worker_fences_reclaimed_generation_and_projects_expired_report(workspaces):
    request, _, a, _, engine = workspaces
    session_id = uuid.UUID(create_session(request, "student_a", a))
    queue_completed_attempt(engine, session_id)
    factory = sessionmaker(engine)

    def claim():
        with factory() as db:
            return queue.claim_next(db, project_terminal_failure)

    old = claim()
    assert old.job_type == "ANSWER_EVALUATION"
    with factory.begin() as db:
        db.get(EvaluationJob, old.id).locked_at = datetime.now(timezone.utc) - timedelta(hours=2)
    if engine.dialect.name == "postgresql":
        with ThreadPoolExecutor(max_workers=2) as pool:
            claims = list(pool.map(lambda _: claim(), range(2)))
        assert sum(item is not None for item in claims) == 1
        current = next(item for item in claims if item is not None)
    else:
        current = claim()
    assert current.id == old.id and current.attempts == old.attempts + 1
    # A stale worker that already obtained output cannot finalize it.
    class Output:
        def model_dump(self, **_):
            return {"stale": True}
    EvaluationWorker(factory, evaluator=lambda **_: Output())._process_answer(old)
    with factory.begin() as db:
        assert db.get(ConversationTurn, old.conversation_turn_id).evaluation_json is None
        assert queue.lock_claim(db, old) is None
        queue.retry_or_fail(db, old, RuntimeError("stale"), project_terminal_failure)
        queue.mark_completed(queue.lock_claim(db, current))

    final = claim()
    assert final.job_type == "FINAL_REPORT"
    with factory.begin() as db:
        job = db.get(EvaluationJob, final.id)
        job.attempts = job.max_attempts
        job.locked_at = datetime.now(timezone.utc) - timedelta(hours=2)
    assert claim() is None
    with factory() as db:
        assert db.get(EvaluationJob, final.id).status == "FAILED"
        result = db.scalar(select(Report).where(Report.interview_session_id == session_id))
        assert result.report_json["report_status"] == "FAILED"
        assert result.report_json["findings"] == []
        assert result.overall_score is None
    assert request("GET", "/platform/operations", "owner_a").status_code == 403
    assert request("GET", "/platform/operations", "platform").json()["evaluation_failures_24h"] == 1
