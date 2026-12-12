"""Project rubric judgments into transcript-backed feedback."""

import re

from app.core.interview_design import RUBRIC_MAX_SCORES, RUBRIC_VERSION, calculate_report_scores
from app.services.answer_evaluation_service import NOT_PRESENT_EVIDENCE


def evidence_spans(answer: str, evidence: str) -> list[dict]:
    if not evidence or evidence.casefold() == NOT_PRESENT_EVIDENCE.casefold():
        return []
    cursor = 0
    spans = []
    for part in re.split(r"(?:\.{3,}|…+)", evidence):
        words = part.strip(" \t\r\n\"'“”‘’.,;:!?").split()
        if not words:
            return []
        pattern = r"(?<!\w)" + r"\s+".join(map(re.escape, words)) + r"(?!\w)"
        match = re.compile(pattern, re.IGNORECASE).search(answer, cursor)
        if not match:
            return []
        start, cursor = match.span()
        spans.append({"start": start, "end": cursor, "quote": answer[start:cursor]})
    return spans


PRACTICE = {
    "ACCURACY": "Check the concepts against a reference, then explain one correct example and one counterexample.",
    "COVERAGE": "List the parts the question asks for, then give a two-minute answer addressing each part.",
    "REASONING": "Compare two possible approaches and explain one trade-off and when it matters.",
    "COMMUNICATION": "Record a 90-second answer that starts with the conclusion and illustrates it with one example.",
}

SIGNIFICANCE = {
    "ACCURACY": "A correct example shows where the concept applies and makes technical errors easier to spot.",
    "COVERAGE": "Addressing each part gives the interviewer enough information to assess the requested topics.",
    "REASONING": "Explaining a trade-off shows when your choice would work and when you would choose differently.",
    "COMMUNICATION": "A clear conclusion and example help the interviewer follow your reasoning.",
}


def normalized_text(value):
    return " ".join(re.findall(r"\w+", value.casefold()))


def finding_feedback(key, answer, topics, strength):
    padded_answer = f" {normalized_text(answer)} "
    mentioned = [topic for topic in topics if f" {normalized_text(topic)} " in padded_answer]
    missing = [topic for topic in topics if topic not in mentioned]
    if strength:
        return {
            "observation": f"The answer explicitly mentioned {', '.join(mentioned)}." if mentioned
            else "The verified excerpt supports this rubric strength.",
        }
    focus = (missing or mentioned or topics)[:2]
    observation = (
        f"The rubric found a coverage gap. The transcript did not explicitly mention {', '.join(missing[:2])}."
        if key == "COVERAGE" and missing else "The rubric marked the quoted answer below the strength threshold for this criterion."
    )
    return {
        "observation": observation, "why_it_matters": SIGNIFICANCE[key],
        "practice": (f"Use {', '.join(focus)} as your practice topic. " if focus else "") + PRACTICE[key],
    }


def public_answer_evaluation(evaluation: dict, answer: str) -> dict:
    if not evaluation.get("evidence_policy"):
        return evaluation
    criteria = []
    for criterion in evaluation["criteria"]:
        spans = evidence_spans(answer, criterion["evidence"])
        criteria.append({
            **criterion,
            "evidence": " … ".join(span["quote"] for span in spans),
            "evidence_verified": bool(spans),
            "awarded_score": criterion["awarded_score"] if spans else None,
        })
    complete = all(criterion["evidence_verified"] for criterion in criteria)
    totals = ("awarded_score", "maximum_score", "score_percentage", "technical_score",
              "communication_score", "technical_percentage", "communication_percentage")
    return {
        "rubric_version": evaluation["rubric_version"],
        "criteria": criteria,
        **{key: evaluation[key] if complete else None for key in totals},
    }


def build_evidence_report(turns, *, failed_jobs: int = 0, terminal_failure: bool = False) -> dict:
    evaluations = []
    findings = []
    question_feedback = []
    evaluated_count = verified_count = 0
    competency_coverage = {key: {"verified": 0, "gaps": 0} for key in RUBRIC_MAX_SCORES}
    for turn in turns:
        exchange = turn.exchange_json or {}
        question_findings = []
        question_feedback.append({
            "turn_number": turn.turn_number, "question": exchange.get("question") or "",
            "judgments": question_findings,
        })
        evaluation = turn.evaluation_json
        if not evaluation:
            continue
        try:
            calculate_report_scores([evaluation])
        except (TypeError, ValueError):
            continue
        evaluated_count += 1
        answer = exchange.get("candidate_answer") or ""
        verified_for_turn = 0
        topics = list(dict.fromkeys(
            str(topic).strip()[:120] for topic in (exchange.get("expected_topics") or []) if str(topic).strip()
        ))[:3]
        for criterion in evaluation["criteria"]:
            if criterion.get("evidence_verified") is False:
                continue
            spans = evidence_spans(answer, criterion.get("evidence") or "")
            if not spans:
                continue
            verified_for_turn += 1
            key = criterion["criterion_id"]
            awarded = criterion["awarded_score"]
            maximum = criterion["maximum_score"]
            competency_coverage[key]["verified"] += 1
            strength = awarded / maximum >= 0.75
            competency_coverage[key]["gaps"] += int(not strength)
            question_findings.append({
                "turn_id": str(turn.id), "turn_number": turn.turn_number,
                "question": exchange.get("question") or "",
                "criterion_id": key, "criterion": criterion["criterion"],
                "kind": "strength" if strength else "practice",
                "awarded_score": awarded, "maximum_score": maximum,
                "spans": spans,
                "practice": "",
                **finding_feedback(key, answer, topics, strength),
            })
        findings.extend(question_findings)
        verified_count += verified_for_turn
        if verified_for_turn == len(RUBRIC_MAX_SCORES):
            evaluations.append(evaluation)

    # Prefer the clearest examples and largest gaps. Include each criterion once
    # per list so the roadmap does not repeat the same exercise.
    strengths, gaps = [], []
    seen = set()
    exercises = set()
    for finding in sorted(findings, key=lambda row: (
        1 - row["awarded_score"] / row["maximum_score"] if row["kind"] == "strength"
        else row["awarded_score"] / row["maximum_score"],
        row["turn_number"],
    )):
        key = (finding["kind"], finding["criterion_id"])
        if key in seen:
            continue
        exercise = normalized_text(finding["practice"])
        if exercise and exercise in exercises:
            continue
        exercises.add(exercise)
        seen.add(key)
        (strengths if finding["kind"] == "strength" else gaps).append(finding)

    complete = bool(turns) and len(evaluations) == len(turns) and not failed_jobs and not terminal_failure
    scores = calculate_report_scores(evaluations) if complete else {}
    expected = len(turns) * len(RUBRIC_MAX_SCORES)
    summary = (
        f"{evaluated_count} of {len(turns)} answers were evaluated. "
        f"{verified_count} of {expected} rubric judgments have transcript evidence."
    )
    if not complete:
        summary += " An overall score requires transcript evidence for every rubric judgment."
    if terminal_failure:
        summary += " The report worker stopped before completing processing."
    return {
        **scores,
        "rubric_version": RUBRIC_VERSION,
        "summary": summary,
        "question_count": len(turns),
        "report_status": "FAILED" if terminal_failure else ("COMPLETED" if complete else "PARTIAL"),
        "evaluation_status": "COMPLETE" if complete else "PARTIAL",
        "evaluated_answer_count": evaluated_count,
        "failed_answer_count": failed_jobs,
        "unverified_evidence_count": expected - verified_count,
        "evidence_coverage": {"verified": verified_count, "total": expected},
        "competency_coverage": competency_coverage,
        "findings": strengths + gaps,
        "question_feedback": question_feedback,
        "narrative_source": "VERIFIED_RUBRIC",
    }
