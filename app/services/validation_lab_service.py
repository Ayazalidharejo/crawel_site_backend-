from datetime import datetime, timezone
from typing import Any

from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.opportunity import Opportunity
from app.models.validation_experiment import (
    ALLOWED_EXPERIMENT_TYPES,
    ValidationExperiment,
)
from app.models.validation_result import (
    ALLOWED_VALIDATION_OUTCOMES,
    ALLOWED_VALIDATION_RECOMMENDATIONS,
    ValidationResult,
)
from app.services.evidence_service import record_evidence


def generate_validation_plan(
    db: Session,
    *,
    owner_user_id: int,
    opportunity: Opportunity,
) -> list[ValidationExperiment]:
    """
    Generate structured, hypothetical validation experiments for an Opportunity
    (Customer Interviews, Landing Page / Waitlist, and Pricing / Willingness-to-Pay test).
    IMPORTANT: Strictly creates 'planned' (is_hypothetical_plan=True) records — NEVER
    marks the opportunity as validated!
    """
    target_profile = ", ".join(opportunity.target_segments_json or ["Target Buyers"])
    plans = [
        {
            "experiment_type": "customer_interview",
            "title": f"Problem Interviews: {opportunity.name[:120]}",
            "hypothesis": f"Target customers ({target_profile}) actively experience: {opportunity.problem_statement[:200]}",
            "target_customer_profile": target_profile,
            "interview_questions": [
                "Walk me through the last time you dealt with this problem.",
                "How often does this happen, and what does it currently cost you in time or money?",
                "What tools or manual workarounds are you using right now?",
                "What is the most frustrating part of your current solution?",
                "If a simpler alternative existed, what would make you switch — and what would stop you?",
            ],
            "success_criteria": "At least 6 of 10 interviewed target customers confirm recurring pain and dissatisfaction with current workarounds.",
            "failure_criteria": "Fewer than 3 of 10 confirm the problem is urgent or worth changing their current workflow.",
            "timeline_days": 10,
        },
        {
            "experiment_type": "landing_page",
            "title": f"Landing Page & Waitlist Test: {opportunity.name[:120]}",
            "hypothesis": f"Clear value proposition ({opportunity.proposed_solution[:180]}) converts cold target visitors into waitlist signups.",
            "target_customer_profile": target_profile,
            "interview_questions": [
                "Which headline / value proposition drove the highest signup rate?",
                "What questions or objections did visitors ask before signing up?",
            ],
            "success_criteria": ">= 10% visitor-to-waitlist conversion rate from targeted traffic (min 100 targeted visitors).",
            "failure_criteria": "< 2% conversion rate after testing 2 distinct value propositions.",
            "timeline_days": 14,
        },
        {
            "experiment_type": "pricing_test",
            "title": f"Willingness-to-Pay & Pricing Test: {opportunity.name[:120]}",
            "hypothesis": f"Target buyers will commit to pay under '{opportunity.business_model}' pricing.",
            "target_customer_profile": target_profile,
            "interview_questions": [
                "At what price does this feel like a bargain vs. too expensive?",
                "Would you pre-order or commit to a paid pilot today?",
            ],
            "success_criteria": "At least 3-5 target buyers commit to a paid pilot, pre-order, or LOI.",
            "failure_criteria": "Zero buyers willing to commit financially despite confirming the problem.",
            "timeline_days": 14,
        },
    ]

    created: list[ValidationExperiment] = []
    for p in plans:
        existing = db.scalar(
            select(ValidationExperiment).where(
                ValidationExperiment.owner_user_id == owner_user_id,
                ValidationExperiment.opportunity_id == opportunity.id,
                ValidationExperiment.experiment_type == p["experiment_type"],
            )
        )
        if existing is not None:
            created.append(existing)
            continue

        exp = ValidationExperiment(
            owner_user_id=owner_user_id,
            opportunity_id=opportunity.id,
            experiment_type=p["experiment_type"],
            title=p["title"],
            hypothesis=p["hypothesis"],
            target_customer_profile=p["target_customer_profile"],
            interview_questions_json=p["interview_questions"],
            success_criteria=p["success_criteria"],
            failure_criteria=p["failure_criteria"],
            timeline_days=p["timeline_days"],
            status="planned",
            is_hypothetical_plan=True,
        )
        db.add(exp)
        db.flush()
        created.append(exp)

    db.commit()
    return created


def record_validation_result(
    db: Session,
    *,
    owner_user_id: int,
    experiment: ValidationExperiment,
    outcome: str,
    actual_notes: str,
    problem_confirmed: bool | None = None,
    willingness_to_pay_confirmed: bool | None = None,
    participants_count: int | None = None,
    key_objections: list[str] | None = None,
    contradicting_evidence_notes: str | None = None,
    recommendation: str = "gather_more_evidence",
) -> ValidationResult:
    """
    Record ACTUAL founder-observed validation results for an experiment.
    Only real recorded results can mark an experiment completed and update
    the parent opportunity status to 'validated' (when both problem & WTP are confirmed).
    """
    if outcome not in ALLOWED_VALIDATION_OUTCOMES:
        raise ValueError(f"Invalid outcome: {outcome}")
    if recommendation not in ALLOWED_VALIDATION_RECOMMENDATIONS:
        recommendation = "gather_more_evidence"
    if not (actual_notes or "").strip():
        raise ValueError("actual_notes are required to record real validation results.")

    clean_notes = actual_notes.strip()

    # Prevent duplicate submissions from inflating cumulative participant totals.
    existing_dup = db.scalar(
        select(ValidationResult).where(
            ValidationResult.owner_user_id == owner_user_id,
            ValidationResult.experiment_id == experiment.id,
            ValidationResult.outcome == outcome,
            ValidationResult.actual_notes == clean_notes,
            ValidationResult.participants_count == participants_count,
        )
    )
    if existing_dup is not None:
        return existing_dup

    ev, _ = record_evidence(
        db,
        owner_user_id=owner_user_id,
        source_name=f"Founder Validation Experiment #{experiment.id}",
        raw_excerpt=f"Outcome: {outcome} | Notes: {clean_notes} | Contradictions: {contradicting_evidence_notes or 'None'}",
        source_type="manual",
        reliability_score=0.9,
        verification_status="VERIFIED FACT",
    )

    res = ValidationResult(
        owner_user_id=owner_user_id,
        experiment_id=experiment.id,
        opportunity_id=experiment.opportunity_id,
        outcome=outcome,
        problem_confirmed=problem_confirmed,
        willingness_to_pay_confirmed=willingness_to_pay_confirmed,
        participants_count=participants_count,
        key_objections_json=key_objections or [],
        contradicting_evidence_notes=contradicting_evidence_notes,
        actual_notes=clean_notes,
        recommendation=recommendation,
        evidence_source_id=ev.id,
        recorded_at=datetime.now(timezone.utc),
    )
    db.add(res)
    db.flush()

    experiment.status = "completed"
    experiment.is_hypothetical_plan = False

    # Method-aware cumulative evidence-quality policy:
    # Sums participants_count ONLY across compatible experiments with the SAME experiment_type
    # for the same opportunity, while checking for any unresolved contradictions.
    opp = db.scalar(select(Opportunity).where(Opportunity.id == experiment.opportunity_id))
    if opp is not None:
        cumulative_participants = int(
            db.scalar(
                select(func.coalesce(func.sum(ValidationResult.participants_count), 0))
                .join(
                    ValidationExperiment,
                    ValidationExperiment.id == ValidationResult.experiment_id,
                )
                .where(
                    ValidationResult.owner_user_id == owner_user_id,
                    ValidationResult.opportunity_id == experiment.opportunity_id,
                    ValidationExperiment.experiment_type == experiment.experiment_type,
                )
            )
            or 0
        )
        has_contradiction = bool((contradicting_evidence_notes or "").strip()) or bool(
            db.scalar(
                select(ValidationResult.id).where(
                    ValidationResult.owner_user_id == owner_user_id,
                    ValidationResult.opportunity_id == experiment.opportunity_id,
                    ValidationResult.contradicting_evidence_notes.isnot(None),
                    func.length(ValidationResult.contradicting_evidence_notes) > 0,
                )
            )
        )
        min_required = (
            settings.VALIDATION_MIN_INTERVIEW_PARTICIPANTS
            if experiment.experiment_type == "customer_interview"
            else settings.VALIDATION_MIN_LANDING_PAGE_PARTICIPANTS
            if experiment.experiment_type in ("landing_page", "waitlist")
            else settings.VALIDATION_MIN_PRICING_COMMITMENTS
            if experiment.experiment_type == "pricing_test"
            else 1
        )
        meets_threshold = cumulative_participants >= min_required
        if outcome == "rejected":
            opp.status = "invalidated"
        elif (
            outcome == "confirmed"
            and problem_confirmed is True
            and willingness_to_pay_confirmed is True
            and meets_threshold
            and not has_contradiction
        ):
            opp.status = "validated"
        elif problem_confirmed is True or willingness_to_pay_confirmed is True:
            opp.status = "partially_validated" if meets_threshold else "needs_more_evidence"
        else:
            opp.status = "validating"

    db.commit()
    db.refresh(res)
    return res


def analyze_opportunity_validation(
    db: Session,
    *,
    owner_user_id: int,
    opportunity_id: int,
) -> dict[str, Any]:
    """Summarize planned vs completed validation experiments and give evidence-backed recommendation."""
    exps = db.scalars(
        select(ValidationExperiment).where(
            ValidationExperiment.owner_user_id == owner_user_id,
            ValidationExperiment.opportunity_id == opportunity_id,
        )
    ).all()
    results = db.scalars(
        select(ValidationResult)
        .where(
            ValidationResult.owner_user_id == owner_user_id,
            ValidationResult.opportunity_id == opportunity_id,
        )
        .order_by(desc(ValidationResult.recorded_at))
    ).all()

    planned_count = sum(1 for e in exps if e.is_hypothetical_plan)
    completed_count = len(results)
    problem_confirmed = any(r.problem_confirmed is True for r in results)
    wtp_confirmed = any(r.willingness_to_pay_confirmed is True for r in results)
    objections = [obj for r in results for obj in (r.key_objections_json or [])]
    contradictions = [r.contradicting_evidence_notes for r in results if r.contradicting_evidence_notes]

    if completed_count == 0:
        verdict = "gather_more_evidence"
        summary = "Only hypothetical validation plans exist; zero real-world experiments have been completed yet."
    elif problem_confirmed and wtp_confirmed and not contradictions:
        verdict = "continue"
        summary = f"Real validation results ({completed_count} completed) confirm both problem and willingness to pay."
    elif any(r.outcome == "rejected" for r in results):
        verdict = "pivot_or_stop"
        summary = f"Recorded experiment(s) rejected core hypothesis; review objections/contradictions before building."
    else:
        verdict = "gather_more_evidence"
        summary = f"Partial validation ({completed_count} completed); willingness to pay or contradicting evidence still unresolved."

    return {
        "opportunity_id": opportunity_id,
        "planned_hypothetical_experiments": planned_count,
        "completed_real_experiments": completed_count,
        "problem_confirmed": problem_confirmed if completed_count > 0 else None,
        "willingness_to_pay_confirmed": wtp_confirmed if completed_count > 0 else None,
        "key_objections": objections,
        "contradicting_evidence": contradictions,
        "verdict": verdict,
        "summary": summary,
    }


def list_validation_experiments(
    db: Session,
    *,
    owner_user_id: int,
    opportunity_id: int | None = None,
    page: int = 1,
    limit: int = 20,
) -> dict[str, Any]:
    safe_page = max(1, page)
    safe_limit = max(1, min(100, limit))
    stmt = select(ValidationExperiment).where(ValidationExperiment.owner_user_id == owner_user_id)
    count_stmt = select(func.count(ValidationExperiment.id)).where(
        ValidationExperiment.owner_user_id == owner_user_id
    )
    if opportunity_id is not None:
        stmt = stmt.where(ValidationExperiment.opportunity_id == opportunity_id)
        count_stmt = count_stmt.where(ValidationExperiment.opportunity_id == opportunity_id)

    total = int(db.scalar(count_stmt) or 0)
    rows = db.scalars(
        stmt.order_by(desc(ValidationExperiment.created_at))
        .offset((safe_page - 1) * safe_limit)
        .limit(safe_limit)
    ).all()

    return {
        "items": [
            {
                "id": e.id,
                "opportunity_id": e.opportunity_id,
                "experiment_type": e.experiment_type,
                "title": e.title,
                "hypothesis": e.hypothesis,
                "target_customer_profile": e.target_customer_profile,
                "interview_questions": e.interview_questions_json or [],
                "success_criteria": e.success_criteria,
                "failure_criteria": e.failure_criteria,
                "timeline_days": e.timeline_days,
                "status": e.status,
                "is_hypothetical_plan": e.is_hypothetical_plan,
            }
            for e in rows
        ],
        "pagination": {
            "page": safe_page,
            "limit": safe_limit,
            "total": total,
            "total_pages": max(1, (total + safe_limit - 1) // safe_limit),
        },
    }
