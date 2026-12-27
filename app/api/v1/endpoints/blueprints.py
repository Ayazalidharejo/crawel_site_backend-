from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user, require_csrf
from app.db.session import get_db
from app.models.blueprint_milestone import ALLOWED_MILESTONE_STATUSES, BlueprintMilestone
from app.models.blueprint_version import BlueprintVersion
from app.models.business_blueprint import BusinessBlueprint
from app.models.opportunity import Opportunity
from app.models.user import User
from app.services.blueprint_service import (
    export_blueprint_markdown,
    generate_business_blueprint,
    list_blueprints,
    update_blueprint_section,
)

router = APIRouter(prefix="/blueprints", tags=["blueprints"])


class BlueprintUpdatePayload(BaseModel):
    status: str | None = None
    section_key: str | None = None
    section_value: Any = None
    change_note: str = Field(default="Section updated", max_length=255)


class MilestoneStatusPayload(BaseModel):
    status: str


@router.post("/generate/{opportunity_id}", dependencies=[Depends(require_csrf)])
def generate_blueprint_endpoint(
    opportunity_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    opp = db.scalar(
        select(Opportunity).where(
            Opportunity.id == opportunity_id,
            Opportunity.owner_user_id == current_user.id,
        )
    )
    if opp is None:
        raise HTTPException(status_code=404, detail="Opportunity not found.")
    bp = generate_business_blueprint(db, owner_user_id=current_user.id, opportunity=opp)
    return {
        "id": bp.id,
        "opportunity_id": bp.opportunity_id,
        "title": bp.title,
        "status": bp.status,
        "version": bp.version,
    }


@router.get("")
def list_blueprints_endpoint(
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return list_blueprints(db, owner_user_id=current_user.id, page=page, limit=limit)


@router.get("/{blueprint_id}")
def get_blueprint_detail_endpoint(
    blueprint_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    bp = db.scalar(
        select(BusinessBlueprint).where(
            BusinessBlueprint.id == blueprint_id,
            BusinessBlueprint.owner_user_id == current_user.id,
        )
    )
    if bp is None:
        raise HTTPException(status_code=404, detail="Blueprint not found.")

    milestones = db.scalars(
        select(BlueprintMilestone)
        .where(BlueprintMilestone.blueprint_id == bp.id)
        .order_by(BlueprintMilestone.id.asc())
    ).all()
    versions = db.scalars(
        select(BlueprintVersion)
        .where(BlueprintVersion.blueprint_id == bp.id)
        .order_by(desc(BlueprintVersion.version_number))
    ).all()

    return {
        "id": bp.id,
        "opportunity_id": bp.opportunity_id,
        "title": bp.title,
        "status": bp.status,
        "version": bp.version,
        "industry": bp.industry,
        "opportunity_size": bp.opportunity_size,
        "executive_summary": bp.executive_summary,
        "sections": bp.sections_json,
        "financial_assumptions": bp.financial_assumptions_json,
        "missing_evidence": bp.missing_evidence_json or [],
        "milestones": [
            {
                "id": m.id,
                "horizon": m.horizon,
                "task": m.task,
                "priority": m.priority,
                "estimated_effort": m.estimated_effort,
                "expected_outcome": m.expected_outcome,
                "success_criteria": m.success_criteria,
                "status": m.status,
            }
            for m in milestones
        ],
        "versions": [
            {
                "version_number": v.version_number,
                "change_note": v.change_note,
                "created_at": v.created_at.isoformat() if v.created_at else None,
            }
            for v in versions
        ],
    }


@router.patch("/{blueprint_id}", dependencies=[Depends(require_csrf)])
def update_blueprint_endpoint(
    blueprint_id: int,
    payload: BlueprintUpdatePayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    bp = db.scalar(
        select(BusinessBlueprint).where(
            BusinessBlueprint.id == blueprint_id,
            BusinessBlueprint.owner_user_id == current_user.id,
        )
    )
    if bp is None:
        raise HTTPException(status_code=404, detail="Blueprint not found.")
    try:
        updated = update_blueprint_section(
            db,
            blueprint=bp,
            section_key=payload.section_key,
            section_value=payload.section_value,
            status=payload.status,
            change_note=payload.change_note,
        )
        return {"id": updated.id, "status": updated.status, "version": updated.version}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.patch("/{blueprint_id}/milestones/{milestone_id}", dependencies=[Depends(require_csrf)])
def update_milestone_status_endpoint(
    blueprint_id: int,
    milestone_id: int,
    payload: MilestoneStatusPayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if payload.status not in ALLOWED_MILESTONE_STATUSES:
        raise HTTPException(status_code=422, detail=f"Invalid milestone status: {payload.status}")
    bp = db.scalar(
        select(BusinessBlueprint).where(
            BusinessBlueprint.id == blueprint_id,
            BusinessBlueprint.owner_user_id == current_user.id,
        )
    )
    if bp is None:
        raise HTTPException(status_code=404, detail="Blueprint not found.")
    ms = db.scalar(
        select(BlueprintMilestone).where(
            BlueprintMilestone.id == milestone_id,
            BlueprintMilestone.blueprint_id == bp.id,
        )
    )
    if ms is None:
        raise HTTPException(status_code=404, detail="Milestone not found.")
    ms.status = payload.status
    db.commit()
    return {"id": ms.id, "status": ms.status}


@router.get("/{blueprint_id}/export")
def export_blueprint_endpoint(
    blueprint_id: int,
    format: str = Query("markdown", pattern="^(markdown|json)$"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    bp = db.scalar(
        select(BusinessBlueprint).where(
            BusinessBlueprint.id == blueprint_id,
            BusinessBlueprint.owner_user_id == current_user.id,
        )
    )
    if bp is None:
        raise HTTPException(status_code=404, detail="Blueprint not found.")
    if format == "json":
        return {
            "id": bp.id,
            "title": bp.title,
            "status": bp.status,
            "version": bp.version,
            "sections": bp.sections_json,
            "financial_assumptions": bp.financial_assumptions_json,
            "missing_evidence": bp.missing_evidence_json or [],
        }
    md = export_blueprint_markdown(db, bp)
    return PlainTextResponse(
        content=md,
        media_type="text/markdown",
        headers={"Content-Disposition": f'attachment; filename="blueprint-{bp.id}.md"'},
    )
