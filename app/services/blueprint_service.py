from typing import Any

from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.models.blueprint_milestone import (
    ALLOWED_MILESTONE_STATUSES,
    BlueprintMilestone,
)
from app.models.blueprint_version import BlueprintVersion
from app.models.business_blueprint import (
    ALLOWED_BLUEPRINT_STATUSES,
    BusinessBlueprint,
)
from app.models.opportunity import Opportunity
from app.models.opportunity_evaluation import OpportunityEvaluation
from app.services.validation_lab_service import analyze_opportunity_validation


def _is_software_opportunity(opp: Opportunity) -> bool:
    blob = f"{opp.industry} {opp.category or ''} {opp.business_model} {opp.proposed_solution}".lower()
    non_software_hints = ("local & traditional", "bakery", "agriculture", "manufacturing", "physical")
    if any(h in blob for h in non_software_hints) and not any(
        sw in blob for sw in ("software", "saas", "app", "web form", "automation", "api", "tool")
    ):
        return False
    return True


def generate_business_blueprint(
    db: Session,
    *,
    owner_user_id: int,
    opportunity: Opportunity,
) -> BusinessBlueprint:
    """
    Generate an evidence-backed, industry/size-adaptive Business Blueprint from an Opportunity.
    - Adapts sections to industry & size (non-software local services skip software architecture).
    - Keeps financial projections explicitly labeled (UNKNOWN / founder_assumption / estimate).
    - Never promises guaranteed profits and never auto-builds a product.
    - Preserves immutable BlueprintVersion history and actionable Roadmap Milestones.
    """
    latest_eval = db.scalar(
        select(OpportunityEvaluation)
        .where(OpportunityEvaluation.opportunity_id == opportunity.id)
        .order_by(desc(OpportunityEvaluation.evaluated_at))
    )
    val_summary = analyze_opportunity_validation(
        db, owner_user_id=owner_user_id, opportunity_id=opportunity.id
    )
    missing_evidence = list(latest_eval.missing_evidence_json or []) if latest_eval else [
        "Opportunity has not been formally evaluated yet."
    ]
    if val_summary["completed_real_experiments"] == 0:
        missing_evidence.append("No real-world customer validation experiments completed yet.")

    is_sw = _is_software_opportunity(opportunity)
    segments = ", ".join(opportunity.target_segments_json or ["Target Customers (Unverified)"])

    sections: dict[str, Any] = {
        "executive_summary": (
            f"{opportunity.name} ({opportunity.opportunity_size}, {opportunity.industry}) addresses: "
            f"{opportunity.problem_statement[:240]}. Current validation status: {opportunity.status}."
        ),
        "opportunity_overview": {
            "industry": opportunity.industry,
            "size": opportunity.opportunity_size,
            "business_model": opportunity.business_model,
            "solo_founder_feasible": opportunity.solo_founder_feasible,
            "development_complexity": opportunity.development_complexity,
        },
        "problem_definition": opportunity.problem_statement,
        "target_customer_segments": opportunity.target_segments_json or ["UNKNOWN — define via interviews"],
        "proposed_solution": opportunity.proposed_solution,
        "value_proposition": f"Focused solution for {segments} solving {opportunity.problem_statement[:180]}",
        "mvp_scope": (
            "Smallest verifiable deliverable to test core value with 5-10 real target buyers before scaling."
        ),
        "competitor_analysis": (
            f"Linked competitor relationships: {len(opportunity.related_competitor_ids_json or [])}. "
            "Verify direct, indirect, substitute, open-source, and manual workarounds."
        ),
        "market_demand_analysis": (
            f"Linked demand signals: {len(opportunity.related_demand_signal_ids_json or [])}. "
            "Signals represent search interest / discussion frequency, NOT guaranteed revenue."
        ),
        "monetization_and_pricing_strategy": {
            "business_model": opportunity.business_model,
            "monetization_options": opportunity.monetization_options_json or [opportunity.business_model],
            "pricing_status": "HYPOTHESIS — requires real willingness-to-pay validation.",
        },
        "go_to_market_and_acquisition": (
            "Start with direct outreach in communities where the documented pain points appeared, "
            "paired with a simple landing page / waitlist test."
        ),
        "operational_requirements": (
            f"Estimated effort: {opportunity.estimated_effort}. Team: {opportunity.team_requirements}."
        ),
        "legal_and_regulatory": "Review standard local business registration, privacy, and industry compliance.",
        "risks_and_unknowns": opportunity.risks_and_unknowns_json or [],
        "unverified_claims_and_missing_evidence": missing_evidence,
        "validation_requirements": val_summary["summary"],
        "success_metrics": [
            "Problem confirmation rate in customer interviews",
            "Waitlist / pilot conversion rate",
            "First paying customers / pre-orders",
        ],
    }

    # Adapt sections: include Technical Requirements ONLY when relevant to software/digital products.
    if is_sw:
        sections["technical_requirements"] = {
            "complexity": opportunity.development_complexity,
            "recommended_approach": "Lean web MVP using standard modern stack; avoid over-engineering before validation.",
        }

    financial_assumptions = {
        "disclaimer": "All financial figures are estimates/assumptions, NOT guaranteed outcomes.",
        "initial_investment": {
            "value": opportunity.initial_investment_range,
            "currency": opportunity.currency,
            "classification": "UNKNOWN" if opportunity.initial_investment_range == "UNKNOWN" else "founder_assumption",
        },
        "operating_costs": {
            "hosting_and_tools": "UNKNOWN (depends on final stack & scale)",
            "marketing": "UNKNOWN (depends on acquisition channel tests)",
            "classification": "UNKNOWN",
        },
        "revenue_scenarios": {
            "notes": opportunity.revenue_potential_notes,
            "classification": "UNKNOWN",
        },
    }

    bp = BusinessBlueprint(
        owner_user_id=owner_user_id,
        opportunity_id=opportunity.id,
        title=f"Business Blueprint: {opportunity.name[:200]}",
        status="generated",
        version=1,
        industry=opportunity.industry,
        opportunity_size=opportunity.opportunity_size,
        sections_json=sections,
        financial_assumptions_json=financial_assumptions,
        evidence_source_ids_json=opportunity.evidence_source_ids_json or [],
        missing_evidence_json=missing_evidence,
        executive_summary=sections["executive_summary"],
    )
    db.add(bp)
    db.flush()

    # Save immutable Version 1 snapshot.
    db.add(
        BlueprintVersion(
            blueprint_id=bp.id,
            version_number=1,
            change_note="Initial evidence-backed blueprint generation",
            sections_snapshot_json=sections,
            financial_snapshot_json=financial_assumptions,
        )
    )

    # Actionable execution roadmap milestones (strictly 'planned', separate from completed work).
    default_milestones = [
        ("first_7_days", "Conduct 5-10 problem-validation interviews with target buyers", "high", "5-8 hours", "Confirm recurring pain and current workarounds", ">= 60% confirm pain"),
        ("first_30_days", "Launch simple landing page / waitlist & test pricing hypothesis", "high", "1-2 weeks", "Measure real signup & willingness-to-pay intent", ">= 10% waitlist conversion or paid pilot commitments"),
        ("first_60_days", "Deliver smallest functional MVP / pilot to early adopters", "medium", "2-4 weeks", "Real usage feedback from first 5-10 customers", "Active weekly usage & retention"),
        ("first_90_days", "Iterate based on real customer objections & establish repeatable acquisition", "medium", "4 weeks", "Repeatable customer acquisition channel", "Consistent paying customers"),
        ("long_term", "Scale operations or expand product scope only after unit economics are proven", "low", "Ongoing", "Sustainable profitable growth", "Positive net retention"),
    ]
    for horizon, task, prio, effort, outcome, criteria in default_milestones:
        db.add(
            BlueprintMilestone(
                blueprint_id=bp.id,
                horizon=horizon,
                task=task,
                priority=prio,
                estimated_effort=effort,
                expected_outcome=outcome,
                success_criteria=criteria,
                status="planned",
            )
        )

    db.commit()
    db.refresh(bp)
    return bp


def update_blueprint_section(
    db: Session,
    *,
    blueprint: BusinessBlueprint,
    section_key: str | None = None,
    section_value: Any = None,
    status: str | None = None,
    change_note: str = "Updated blueprint",
) -> BusinessBlueprint:
    """Update a single section or status without overwriting the entire blueprint; saves version history."""
    if status is not None:
        if status not in ALLOWED_BLUEPRINT_STATUSES:
            raise ValueError(f"Invalid blueprint status: {status}")
        blueprint.status = status

    if section_key:
        updated_sections = dict(blueprint.sections_json or {})
        updated_sections[section_key] = section_value
        blueprint.sections_json = updated_sections
        if section_key == "executive_summary" and isinstance(section_value, str):
            blueprint.executive_summary = section_value

    blueprint.version += 1
    db.add(
        BlueprintVersion(
            blueprint_id=blueprint.id,
            version_number=blueprint.version,
            change_note=change_note[:255],
            sections_snapshot_json=blueprint.sections_json,
            financial_snapshot_json=blueprint.financial_assumptions_json,
        )
    )
    db.commit()
    db.refresh(blueprint)
    return blueprint


def export_blueprint_markdown(db: Session, blueprint: BusinessBlueprint) -> str:
    """Render a BusinessBlueprint + its milestones into clean, portable Markdown."""
    milestones = db.scalars(
        select(BlueprintMilestone)
        .where(BlueprintMilestone.blueprint_id == blueprint.id)
        .order_by(BlueprintMilestone.id.asc())
    ).all()

    lines = [
        f"# {blueprint.title}",
        "",
        f"- **Status**: {blueprint.status}",
        f"- **Version**: v{blueprint.version}",
        f"- **Industry**: {blueprint.industry}",
        f"- **Opportunity Size**: {blueprint.opportunity_size}",
        "",
        "## Executive Summary",
        blueprint.executive_summary,
        "",
        "## Sections",
    ]
    for k, v in (blueprint.sections_json or {}).items():
        lines.append(f"### {k.replace('_', ' ').title()}")
        lines.append(str(v))
        lines.append("")

    lines.append("## Execution Roadmap")
    for m in milestones:
        lines.append(f"- **[{m.status.upper()}] ({m.horizon})** {m.task} — *Success*: {m.success_criteria}")

    return "\n".join(lines)


def list_blueprints(
    db: Session,
    *,
    owner_user_id: int,
    page: int = 1,
    limit: int = 20,
) -> dict[str, Any]:
    safe_page = max(1, page)
    safe_limit = max(1, min(100, limit))
    total = int(
        db.scalar(
            select(func.count(BusinessBlueprint.id)).where(
                BusinessBlueprint.owner_user_id == owner_user_id
            )
        )
        or 0
    )
    rows = db.scalars(
        select(BusinessBlueprint)
        .where(BusinessBlueprint.owner_user_id == owner_user_id)
        .order_by(desc(BusinessBlueprint.updated_at))
        .offset((safe_page - 1) * safe_limit)
        .limit(safe_limit)
    ).all()

    return {
        "items": [
            {
                "id": b.id,
                "opportunity_id": b.opportunity_id,
                "title": b.title,
                "status": b.status,
                "version": b.version,
                "industry": b.industry,
                "opportunity_size": b.opportunity_size,
                "executive_summary": b.executive_summary,
                "updated_at": b.updated_at.isoformat() if b.updated_at else None,
            }
            for b in rows
        ],
        "pagination": {
            "page": safe_page,
            "limit": safe_limit,
            "total": total,
            "total_pages": max(1, (total + safe_limit - 1) // safe_limit),
        },
    }
