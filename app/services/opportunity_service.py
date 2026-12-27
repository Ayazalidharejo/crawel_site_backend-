import re
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.competitor_relationship import CompetitorRelationship
from app.models.evidence_source import EvidenceSource
from app.models.market_demand_signal import MarketDemandSignal
from app.models.opportunity import (
    ALLOWED_COMPLEXITY_LEVELS,
    ALLOWED_OPPORTUNITY_SIZES,
    Opportunity,
)
from app.models.opportunity_evaluation import OpportunityEvaluation
from app.models.opportunity_score import OpportunityScore
from app.models.pain_point import PainPoint
from app.models.pricing_plan import PricingPlan
from app.models.product import Product


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").strip().lower()).strip("-")[:120] or "opportunity"


def _default_feasibility_for_size(size: str) -> tuple[str, bool | None, str]:
    """Return conservative (development_complexity, solo_founder_feasible, estimated_effort) hints."""
    if size == "tiny_micro":
        return "low", True, "1-3 weeks (estimated, depends on scope)"
    if size == "small_niche":
        return "low", True, "3-8 weeks (estimated, depends on scope)"
    if size == "medium":
        return "medium", False, "2-6 months (estimated)"
    if size == "large_enterprise":
        return "high", False, "6-18+ months (estimated)"
    return "unknown", None, "UNKNOWN"


def discover_opportunities_from_intelligence(
    db: Session,
    *,
    owner_user_id: int,
    limit: int = 25,
) -> dict[str, Any]:
    """
    Evidence-gated opportunity detection from Phase 2 & Phase 3 DB intelligence.
    Never creates an opportunity without supporting evidence (PainPoints or MarketDemandSignals).
    Deduplicates by canonical_key while preserving distinct segments and business models.
    """
    safe_limit = max(1, min(100, limit))
    pains = db.scalars(
        select(PainPoint)
        .where(PainPoint.owner_user_id == owner_user_id)
        .order_by(desc(PainPoint.mention_count), desc(PainPoint.last_seen_at))
        .limit(safe_limit)
    ).all()

    created_count = 0
    updated_count = 0
    now = datetime.now(timezone.utc)

    for pain in pains:
        # Must have traceable supporting evidence — never fabricate without evidence.
        if not pain.supporting_evidence_id:
            continue

        size = pain.opportunity_size_hint if pain.opportunity_size_hint in ALLOWED_OPPORTUNITY_SIZES else "unknown"
        complexity, solo_ok, effort = _default_feasibility_for_size(size)
        industry = pain.industry or "General"
        segment = pain.affected_segment or "General Users"

        # Match related demand signals & competitors in DB.
        topic_token = pain.canonical_key.split(":")[0].replace("-", " ").strip()
        demand_ids = [
            s.id
            for s in db.scalars(
                select(MarketDemandSignal)
                .where(
                    MarketDemandSignal.owner_user_id == owner_user_id,
                    MarketDemandSignal.topic.ilike(f"%{topic_token[:40]}%"),
                )
                .limit(10)
            ).all()
        ]
        comp_ids = (
            [
                c.id
                for c in db.scalars(
                    select(CompetitorRelationship)
                    .where(
                        CompetitorRelationship.owner_user_id == owner_user_id,
                        CompetitorRelationship.product_id == pain.product_id,
                    )
                    .limit(10)
                ).all()
            ]
            if pain.product_id
            else []
        )

        # Infer business model conservatively from pain category.
        if pain.category == "expensive":
            bmodel = "Affordable Alternative / Freemium"
            sol_prefix = "Build a simpler, lower-cost alternative addressing"
        elif pain.category == "manual_task":
            bmodel = "Automation Tool / Utility"
            sol_prefix = "Automate the repetitive workflow behind"
        elif pain.category == "poor_integration":
            bmodel = "Integration / Connector Tool"
            sol_prefix = "Provide reliable native integrations solving"
        else:
            bmodel = "Focused Niche Solution"
            sol_prefix = "Address the documented customer pain around"

        canonical_key = f"{_slug(pain.canonical_key)}:{_slug(segment)}:{_slug(bmodel)}"[:255]
        ev_ids = [pain.supporting_evidence_id]
        if pain.contradicting_evidence_id:
            ev_ids.append(pain.contradicting_evidence_id)

        existing = db.scalar(
            select(Opportunity).where(
                Opportunity.owner_user_id == owner_user_id,
                Opportunity.canonical_key == canonical_key,
            )
        )
        if existing is None:
            opp = Opportunity(
                owner_user_id=owner_user_id,
                canonical_key=canonical_key,
                name=f"{topic_token.title() or 'Niche'} — {pain.category.replace('_', ' ').title()} Opportunity",
                description=pain.problem_description,
                industry=industry,
                category=pain.category,
                problem_statement=pain.problem_description,
                proposed_solution=f"{sol_prefix}: {pain.problem_description[:240]}",
                target_segments_json=[segment],
                opportunity_size=size,
                business_model=bmodel,
                initial_investment_range="UNKNOWN",
                currency="USD",
                development_complexity=complexity,
                solo_founder_feasible=solo_ok,
                team_requirements="Solo founder or small team" if solo_ok else "UNKNOWN",
                estimated_effort=effort,
                operational_complexity=complexity,
                acquisition_difficulty="unknown",
                monetization_options_json=[bmodel],
                revenue_potential_notes="UNKNOWN — requires real customer willingness-to-pay validation.",
                risks_and_unknowns_json=[
                    "Mention count is not unique customer count.",
                    "Willingness to pay not yet validated with real buyers.",
                ],
                related_product_ids_json=[pain.product_id] if pain.product_id else [],
                related_pain_point_ids_json=[pain.id],
                related_competitor_ids_json=comp_ids,
                related_demand_signal_ids_json=demand_ids,
                evidence_source_ids_json=ev_ids,
                status="discovered",
                confidence=pain.confidence,
                first_discovered_at=now,
            )
            db.add(opp)
            db.flush()
            created_count += 1
        else:
            existing.related_demand_signal_ids_json = sorted(
                set((existing.related_demand_signal_ids_json or []) + demand_ids)
            )
            existing.related_competitor_ids_json = sorted(
                set((existing.related_competitor_ids_json or []) + comp_ids)
            )
            existing.evidence_source_ids_json = sorted(
                set((existing.evidence_source_ids_json or []) + ev_ids)
            )
            updated_count += 1

    db.commit()
    return {
        "pain_points_scanned": len(pains),
        "opportunities_created": created_count,
        "opportunities_updated": updated_count,
    }


def evaluate_opportunity(
    db: Session,
    *,
    opportunity: Opportunity,
    weights_override: dict[str, int] | None = None,
    algorithm_version: str | None = None,
) -> OpportunityEvaluation:
    """
    Run explainable, scale-fair 100-point scoring on an Opportunity.
    - Saves immutable weights_snapshot_json & algorithm_version so historical evaluations never drift.
    - Unknown criteria stay is_unknown=True with score=None (never forced to 0 or max).
    - Keeps evidence_confidence and evidence_completeness strictly separate from total_score.
    - Fair to tiny_micro & small_niche opportunities (does not penalize smaller absolute TAM).
    """
    weights = dict(weights_override or settings.opportunity_scoring_weights)
    version = algorithm_version or settings.OPPORTUNITY_SCORING_VERSION

    pain_ids = opportunity.related_pain_point_ids_json or []
    demand_ids = opportunity.related_demand_signal_ids_json or []
    comp_ids = opportunity.related_competitor_ids_json or []
    prod_ids = opportunity.related_product_ids_json or []

    pains = (
        db.scalars(select(PainPoint).where(PainPoint.id.in_(pain_ids))).all() if pain_ids else []
    )
    demands = (
        db.scalars(select(MarketDemandSignal).where(MarketDemandSignal.id.in_(demand_ids))).all()
        if demand_ids
        else []
    )
    comps = (
        db.scalars(select(CompetitorRelationship).where(CompetitorRelationship.id.in_(comp_ids))).all()
        if comp_ids
        else []
    )
    pricing_plans = (
        db.scalars(select(PricingPlan).where(PricingPlan.product_id.in_(prod_ids))).all()
        if prod_ids
        else []
    )

    negative_evidence: list[str] = []
    for p in pains:
        if p.contradicting_evidence_id:
            negative_evidence.append(f"PainPoint #{p.id} has contradicting evidence (#{p.contradicting_evidence_id}).")

    criteria_results: list[dict[str, Any]] = []

    # 1. Market Demand (default weight 20)
    w_md = float(weights.get("market_demand", 20))
    if demands:
        ratio = min(1.0, 0.45 + 0.15 * len(demands))
        criteria_results.append({
            "criterion_key": "market_demand",
            "score": round(w_md * ratio, 2),
            "max_score": w_md,
            "is_unknown": False,
            "explanation": f"Backed by {len(demands)} provenance-tracked demand signal(s).",
            "supporting_evidence": [f"{d.source_name}: {d.metric_value_text} ({d.data_nature})" for d in demands[:4]],
            "contradicting_evidence": [],
            "missing_information": None,
            "confidence": round(sum(d.confidence for d in demands) / len(demands), 2),
        })
    else:
        criteria_results.append({
            "criterion_key": "market_demand",
            "score": None,
            "max_score": w_md,
            "is_unknown": True,
            "explanation": "Insufficient demand evidence; marked UNKNOWN.",
            "supporting_evidence": [],
            "contradicting_evidence": [],
            "missing_information": "Collect MarketDemandSignals (search interest, discussions, or launch activity).",
            "confidence": 0.0,
        })

    # 2. Problem Severity (default weight 15)
    w_ps = float(weights.get("problem_severity", 15))
    if pains:
        sev_map = {"critical": 0.95, "high": 0.85, "medium": 0.65, "low": 0.45}
        best_ratio = max(sev_map.get(p.severity, 0.5) for p in pains)
        contra = [f"Contradicting evidence #{p.contradicting_evidence_id}" for p in pains if p.contradicting_evidence_id]
        criteria_results.append({
            "criterion_key": "problem_severity",
            "score": round(w_ps * best_ratio, 2),
            "max_score": w_ps,
            "is_unknown": False,
            "explanation": f"Derived from {len(pains)} documented pain point(s) (max severity: {pains[0].severity}).",
            "supporting_evidence": [p.problem_description[:160] for p in pains[:3]],
            "contradicting_evidence": contra,
            "missing_information": None,
            "confidence": round(sum(p.confidence for p in pains) / len(pains), 2),
        })
    else:
        criteria_results.append({
            "criterion_key": "problem_severity",
            "score": None,
            "max_score": w_ps,
            "is_unknown": True,
            "explanation": "No linked customer pain points yet; marked UNKNOWN.",
            "supporting_evidence": [],
            "contradicting_evidence": [],
            "missing_information": "Collect real customer pain points from public discussions.",
            "confidence": 0.0,
        })

    # 3. Willingness to Pay (default weight 15)
    w_wtp = float(weights.get("willingness_to_pay", 15))
    if pricing_plans:
        criteria_results.append({
            "criterion_key": "willingness_to_pay",
            "score": round(w_wtp * 0.72, 2),
            "max_score": w_wtp,
            "is_unknown": False,
            "explanation": f"Observed {len(pricing_plans)} active pricing plan(s) on related product(s).",
            "supporting_evidence": [f"{pl.plan_name}: {pl.price_text}" for pl in pricing_plans[:4]],
            "contradicting_evidence": [],
            "missing_information": "Direct buyer interviews still needed to validate price sensitivity.",
            "confidence": 0.65,
        })
    else:
        criteria_results.append({
            "criterion_key": "willingness_to_pay",
            "score": None,
            "max_score": w_wtp,
            "is_unknown": True,
            "explanation": "No observed pricing plans or payment proof yet; marked UNKNOWN.",
            "supporting_evidence": [],
            "contradicting_evidence": [],
            "missing_information": "Need pricing observations or customer willingness-to-pay tests.",
            "confidence": 0.0,
        })

    # 4. Competition Gap (default weight 15)
    w_cg = float(weights.get("competition_gap", 15))
    if comps:
        weaknesses = [w for c in comps for w in (c.documented_weaknesses_json or [])]
        ratio = 0.78 if weaknesses else 0.55
        criteria_results.append({
            "criterion_key": "competition_gap",
            "score": round(w_cg * ratio, 2),
            "max_score": w_cg,
            "is_unknown": False,
            "explanation": f"Analyzed {len(comps)} evidence-backed competitor(s) with {len(weaknesses)} documented weakness(es).",
            "supporting_evidence": [f"{c.competitor_name} ({c.relationship_type})" for c in comps[:4]],
            "contradicting_evidence": [],
            "missing_information": None if weaknesses else "Document specific competitor weaknesses with evidence.",
            "confidence": round(sum(c.confidence for c in comps) / len(comps), 2),
        })
    else:
        criteria_results.append({
            "criterion_key": "competition_gap",
            "score": None,
            "max_score": w_cg,
            "is_unknown": True,
            "explanation": "No evidence-backed competitor relationships analyzed yet; marked UNKNOWN.",
            "supporting_evidence": [],
            "contradicting_evidence": [],
            "missing_information": "Add direct, indirect, substitute, open-source, or manual-workflow competitors.",
            "confidence": 0.0,
        })

    # 5. Market Accessibility (default weight 10) — scale-fair!
    w_ma = float(weights.get("market_accessibility", 10))
    if opportunity.opportunity_size in ("tiny_micro", "small_niche"):
        criteria_results.append({
            "criterion_key": "market_accessibility",
            "score": round(w_ma * 0.80, 2),
            "max_score": w_ma,
            "is_unknown": False,
            "explanation": f"Scale-fair assessment: {opportunity.opportunity_size} opportunities typically reach niche buyers via direct channels without enterprise sales cycles.",
            "supporting_evidence": [f"Opportunity size: {opportunity.opportunity_size}"],
            "contradicting_evidence": [],
            "missing_information": None,
            "confidence": 0.6,
        })
    elif opportunity.opportunity_size in ("medium", "large_enterprise"):
        ratio = 0.55 if opportunity.opportunity_size == "medium" else 0.40
        criteria_results.append({
            "criterion_key": "market_accessibility",
            "score": round(w_ma * ratio, 2),
            "max_score": w_ma,
            "is_unknown": False,
            "explanation": f"Scale-fair assessment: {opportunity.opportunity_size} opportunities carry longer sales cycles and higher acquisition friction.",
            "supporting_evidence": [f"Opportunity size: {opportunity.opportunity_size}"],
            "contradicting_evidence": [],
            "missing_information": None,
            "confidence": 0.55,
        })
    else:
        criteria_results.append({
            "criterion_key": "market_accessibility",
            "score": None,
            "max_score": w_ma,
            "is_unknown": True,
            "explanation": "Opportunity size/channel accessibility is unknown.",
            "supporting_evidence": [],
            "contradicting_evidence": [],
            "missing_information": "Classify opportunity size and customer acquisition channels.",
            "confidence": 0.0,
        })

    # 6. Development Feasibility (default weight 10) — rewards low complexity & solo-founder feasibility!
    w_df = float(weights.get("development_feasibility", 10))
    comp_map = {"low": 0.90, "medium": 0.65, "high": 0.40}
    if opportunity.development_complexity in comp_map:
        ratio = comp_map[opportunity.development_complexity]
        criteria_results.append({
            "criterion_key": "development_feasibility",
            "score": round(w_df * ratio, 2),
            "max_score": w_df,
            "is_unknown": False,
            "explanation": f"Complexity is '{opportunity.development_complexity}' (solo_founder_feasible={opportunity.solo_founder_feasible}).",
            "supporting_evidence": [f"Estimated effort: {opportunity.estimated_effort}"],
            "contradicting_evidence": [],
            "missing_information": None,
            "confidence": 0.65,
        })
    else:
        criteria_results.append({
            "criterion_key": "development_feasibility",
            "score": None,
            "max_score": w_df,
            "is_unknown": True,
            "explanation": "Development complexity is unknown.",
            "supporting_evidence": [],
            "contradicting_evidence": [],
            "missing_information": "Assess technical complexity and required skills.",
            "confidence": 0.0,
        })

    # 7. Monetization Potential (default weight 10) — scale-fair, never based solely on billion-dollar TAM!
    w_mp = float(weights.get("monetization_potential", 10))
    if opportunity.business_model and opportunity.business_model != "Unknown":
        criteria_results.append({
            "criterion_key": "monetization_potential",
            "score": round(w_mp * 0.70, 2),
            "max_score": w_mp,
            "is_unknown": False,
            "explanation": f"Clear business model hypothesis ('{opportunity.business_model}') appropriate for {opportunity.opportunity_size} scale.",
            "supporting_evidence": [f"Business model: {opportunity.business_model}"],
            "contradicting_evidence": [],
            "missing_information": "Requires real pricing validation.",
            "confidence": 0.55,
        })
    else:
        criteria_results.append({
            "criterion_key": "monetization_potential",
            "score": None,
            "max_score": w_mp,
            "is_unknown": True,
            "explanation": "Monetization model is unknown.",
            "supporting_evidence": [],
            "contradicting_evidence": [],
            "missing_information": "Identify realistic monetization options.",
            "confidence": 0.0,
        })

    # 8. Differentiation (default weight 5)
    w_diff = float(weights.get("differentiation", 5))
    if opportunity.proposed_solution and comps:
        criteria_results.append({
            "criterion_key": "differentiation",
            "score": round(w_diff * 0.70, 2),
            "max_score": w_diff,
            "is_unknown": False,
            "explanation": "Proposed solution differentiates against documented competitor relationships.",
            "supporting_evidence": [opportunity.proposed_solution[:160]],
            "contradicting_evidence": [],
            "missing_information": None,
            "confidence": 0.6,
        })
    else:
        criteria_results.append({
            "criterion_key": "differentiation",
            "score": None,
            "max_score": w_diff,
            "is_unknown": True,
            "explanation": "Cannot verify differentiation without competitor evidence; marked UNKNOWN.",
            "supporting_evidence": [],
            "contradicting_evidence": [],
            "missing_information": "Compare against direct/indirect/manual-workflow competitors.",
            "confidence": 0.0,
        })

    evaluated = [c for c in criteria_results if not c["is_unknown"] and c["score"] is not None]
    missing_list = [
        f"{c['criterion_key']}: {c['missing_information']}"
        for c in criteria_results
        if c["is_unknown"] and c["missing_information"]
    ]

    total_score = round(sum(float(c["score"]) for c in evaluated), 2) if evaluated else None
    max_eval = round(sum(float(c["max_score"]) for c in evaluated), 2)
    max_possible = round(sum(float(c["max_score"]) for c in criteria_results), 2)
    completeness = round(len(evaluated) / len(criteria_results), 2) if criteria_results else 0.0
    confidence = (
        round(sum(float(c["confidence"]) for c in evaluated) / len(evaluated), 2)
        if evaluated
        else 0.0
    )

    now = datetime.now(timezone.utc)
    evaluation = OpportunityEvaluation(
        opportunity_id=opportunity.id,
        algorithm_version=version,
        weights_snapshot_json=weights,
        total_score=total_score,
        max_evaluated_score=max_eval,
        max_possible_score=max_possible,
        evidence_confidence=confidence,
        evidence_completeness=completeness,
        missing_evidence_json=missing_list,
        negative_evidence_json=negative_evidence,
        summary_explanation=(
            f"Evaluated {len(evaluated)}/{len(criteria_results)} criteria "
            f"(score {total_score if total_score is not None else 'UNKNOWN'}/{max_eval}, "
            f"confidence {int(confidence * 100)}%, completeness {int(completeness * 100)}%)."
        ),
        evaluated_at=now,
    )
    db.add(evaluation)
    db.flush()

    for c in criteria_results:
        db.add(
            OpportunityScore(
                evaluation_id=evaluation.id,
                criterion_key=c["criterion_key"],
                score=c["score"],
                max_score=c["max_score"],
                is_unknown=c["is_unknown"],
                explanation=c["explanation"],
                supporting_evidence_json=c["supporting_evidence"],
                contradicting_evidence_json=c["contradicting_evidence"],
                missing_information=c["missing_information"],
                confidence=c["confidence"],
            )
        )

    opportunity.last_evaluated_at = now
    opportunity.confidence = confidence
    opportunity.status = "evaluated"
    db.commit()
    db.refresh(evaluation)
    return evaluation


def _serialize_evaluation(db: Session, ev: OpportunityEvaluation | None) -> dict[str, Any] | None:
    if ev is None:
        return None
    scores = db.scalars(
        select(OpportunityScore).where(OpportunityScore.evaluation_id == ev.id)
    ).all()
    return {
        "id": ev.id,
        "algorithm_version": ev.algorithm_version,
        "weights_snapshot": ev.weights_snapshot_json,
        "total_score": ev.total_score,
        "max_evaluated_score": ev.max_evaluated_score,
        "max_possible_score": ev.max_possible_score,
        "evidence_confidence": ev.evidence_confidence,
        "evidence_completeness": ev.evidence_completeness,
        "missing_evidence": ev.missing_evidence_json or [],
        "negative_evidence": ev.negative_evidence_json or [],
        "summary_explanation": ev.summary_explanation,
        "evaluated_at": ev.evaluated_at.isoformat() if ev.evaluated_at else None,
        "criteria": [
            {
                "criterion_key": s.criterion_key,
                "score": s.score,
                "max_score": s.max_score,
                "is_unknown": s.is_unknown,
                "explanation": s.explanation,
                "supporting_evidence": s.supporting_evidence_json or [],
                "contradicting_evidence": s.contradicting_evidence_json or [],
                "missing_information": s.missing_information,
                "confidence": s.confidence,
            }
            for s in scores
        ],
    }


def list_opportunities(
    db: Session,
    *,
    owner_user_id: int,
    page: int = 1,
    limit: int = 20,
    search: str = "",
    size: str = "ALL",
    industry: str = "ALL",
    business_model: str = "ALL",
    complexity: str = "ALL",
    solo_feasible: bool | None = None,
    min_confidence: float | None = None,
) -> dict[str, Any]:
    safe_page = max(1, page)
    safe_limit = max(1, min(100, limit))

    stmt = select(Opportunity).where(Opportunity.owner_user_id == owner_user_id)
    count_stmt = select(func.count(Opportunity.id)).where(Opportunity.owner_user_id == owner_user_id)

    q = search.strip()
    if q:
        like = f"%{q}%"
        cond = (Opportunity.name.ilike(like)) | (Opportunity.problem_statement.ilike(like))
        stmt = stmt.where(cond)
        count_stmt = count_stmt.where(cond)
    if size and size != "ALL" and size in ALLOWED_OPPORTUNITY_SIZES:
        stmt = stmt.where(Opportunity.opportunity_size == size)
        count_stmt = count_stmt.where(Opportunity.opportunity_size == size)
    if industry and industry != "ALL":
        stmt = stmt.where(Opportunity.industry == industry)
        count_stmt = count_stmt.where(Opportunity.industry == industry)
    if business_model and business_model != "ALL":
        stmt = stmt.where(Opportunity.business_model == business_model)
        count_stmt = count_stmt.where(Opportunity.business_model == business_model)
    if complexity and complexity != "ALL" and complexity in ALLOWED_COMPLEXITY_LEVELS:
        stmt = stmt.where(Opportunity.development_complexity == complexity)
        count_stmt = count_stmt.where(Opportunity.development_complexity == complexity)
    if solo_feasible is not None:
        stmt = stmt.where(Opportunity.solo_founder_feasible.is_(solo_feasible))
        count_stmt = count_stmt.where(Opportunity.solo_founder_feasible.is_(solo_feasible))
    if min_confidence is not None:
        stmt = stmt.where(Opportunity.confidence >= min_confidence)
        count_stmt = count_stmt.where(Opportunity.confidence >= min_confidence)

    total = int(db.scalar(count_stmt) or 0)
    rows = db.scalars(
        stmt.order_by(desc(Opportunity.updated_at))
        .offset((safe_page - 1) * safe_limit)
        .limit(safe_limit)
    ).all()

    items = []
    for o in rows:
        latest_ev = db.scalar(
            select(OpportunityEvaluation)
            .where(OpportunityEvaluation.opportunity_id == o.id)
            .order_by(desc(OpportunityEvaluation.evaluated_at))
        )
        items.append(
            {
                "id": o.id,
                "name": o.name,
                "description": o.description,
                "industry": o.industry,
                "category": o.category,
                "opportunity_size": o.opportunity_size,
                "business_model": o.business_model,
                "initial_investment_range": o.initial_investment_range,
                "development_complexity": o.development_complexity,
                "solo_founder_feasible": o.solo_founder_feasible,
                "status": o.status,
                "confidence": o.confidence,
                "latest_score": latest_ev.total_score if latest_ev else None,
                "max_evaluated_score": latest_ev.max_evaluated_score if latest_ev else None,
                "evidence_completeness": latest_ev.evidence_completeness if latest_ev else 0.0,
                "last_evaluated_at": o.last_evaluated_at.isoformat() if o.last_evaluated_at else None,
            }
        )

    return {
        "items": items,
        "pagination": {
            "page": safe_page,
            "limit": safe_limit,
            "total": total,
            "total_pages": max(1, (total + safe_limit - 1) // safe_limit),
        },
    }


def get_opportunity_detail(
    db: Session,
    *,
    owner_user_id: int,
    opportunity_id: int,
) -> dict[str, Any] | None:
    o = db.scalar(
        select(Opportunity).where(
            Opportunity.id == opportunity_id,
            Opportunity.owner_user_id == owner_user_id,
        )
    )
    if o is None:
        return None

    evals = db.scalars(
        select(OpportunityEvaluation)
        .where(OpportunityEvaluation.opportunity_id == o.id)
        .order_by(desc(OpportunityEvaluation.evaluated_at))
        .limit(5)
    ).all()
    ev_ids = o.evidence_source_ids_json or []
    ev_sources = (
        db.scalars(select(EvidenceSource).where(EvidenceSource.id.in_(ev_ids))).all()
        if ev_ids
        else []
    )

    return {
        "id": o.id,
        "name": o.name,
        "description": o.description,
        "industry": o.industry,
        "category": o.category,
        "subcategory": o.subcategory,
        "problem_statement": o.problem_statement,
        "proposed_solution": o.proposed_solution,
        "target_segments": o.target_segments_json or [],
        "opportunity_size": o.opportunity_size,
        "business_model": o.business_model,
        "initial_investment_range": o.initial_investment_range,
        "currency": o.currency,
        "development_complexity": o.development_complexity,
        "solo_founder_feasible": o.solo_founder_feasible,
        "team_requirements": o.team_requirements,
        "estimated_effort": o.estimated_effort,
        "revenue_potential_notes": o.revenue_potential_notes,
        "risks_and_unknowns": o.risks_and_unknowns_json or [],
        "status": o.status,
        "confidence": o.confidence,
        "latest_evaluation": _serialize_evaluation(db, evals[0]) if evals else None,
        "evaluation_history_count": len(evals),
        "evidence_sources": [
            {
                "id": e.id,
                "source_name": e.source_name,
                "source_url": e.source_url,
                "sanitized_excerpt": e.sanitized_excerpt,
                "verification_status": e.verification_status,
            }
            for e in ev_sources
        ],
    }


def compare_opportunities(
    db: Session,
    *,
    owner_user_id: int,
    opportunity_ids: list[int],
) -> dict[str, Any]:
    """Compare multiple opportunities side-by-side across all scoring, feasibility & size dimensions."""
    opps = db.scalars(
        select(Opportunity).where(
            Opportunity.owner_user_id == owner_user_id,
            Opportunity.id.in_(opportunity_ids[:10]),
        )
    ).all()

    compared = []
    for o in opps:
        latest_ev = db.scalar(
            select(OpportunityEvaluation)
            .where(OpportunityEvaluation.opportunity_id == o.id)
            .order_by(desc(OpportunityEvaluation.evaluated_at))
        )
        ev_data = _serialize_evaluation(db, latest_ev)
        compared.append(
            {
                "id": o.id,
                "name": o.name,
                "industry": o.industry,
                "opportunity_size": o.opportunity_size,
                "business_model": o.business_model,
                "initial_investment_range": o.initial_investment_range,
                "development_complexity": o.development_complexity,
                "solo_founder_feasible": o.solo_founder_feasible,
                "total_score": ev_data["total_score"] if ev_data else None,
                "max_evaluated_score": ev_data["max_evaluated_score"] if ev_data else None,
                "evidence_confidence": ev_data["evidence_confidence"] if ev_data else o.confidence,
                "evidence_completeness": ev_data["evidence_completeness"] if ev_data else 0.0,
                "missing_evidence": ev_data["missing_evidence"] if ev_data else [],
                "criteria": ev_data["criteria"] if ev_data else [],
            }
        )
    return {"count": len(compared), "opportunities": compared}
