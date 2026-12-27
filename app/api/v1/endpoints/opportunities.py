from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user, require_csrf
from app.core.config import settings
from app.db.session import get_db
from app.models.opportunity import Opportunity
from app.models.user import User
from app.services.opportunity_service import (
    _serialize_evaluation,
    compare_opportunities,
    discover_opportunities_from_intelligence,
    evaluate_opportunity,
    get_opportunity_detail,
    list_opportunities,
)

router = APIRouter(prefix="/opportunities", tags=["opportunities"])


class DiscoverOpportunitiesRequest(BaseModel):
    limit: int = Field(default=25, ge=1, le=100)


@router.get("/scoring-config")
def get_scoring_config(current_user: User = Depends(get_current_user)):
    return {
        "algorithm_version": settings.OPPORTUNITY_SCORING_VERSION,
        "weights": settings.opportunity_scoring_weights,
        "total_weight": sum(settings.opportunity_scoring_weights.values()),
    }


@router.post("/discover", dependencies=[Depends(require_csrf)])
def discover_opportunities_endpoint(
    payload: DiscoverOpportunitiesRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return discover_opportunities_from_intelligence(
        db, owner_user_id=current_user.id, limit=payload.limit
    )


@router.get("")
def list_opportunities_endpoint(
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    search: str = Query(""),
    size: str = Query("ALL"),
    industry: str = Query("ALL"),
    business_model: str = Query("ALL"),
    complexity: str = Query("ALL"),
    solo_feasible: bool | None = Query(default=None),
    min_confidence: float | None = Query(default=None, ge=0.0, le=1.0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return list_opportunities(
        db,
        owner_user_id=current_user.id,
        page=page,
        limit=limit,
        search=search,
        size=size,
        industry=industry,
        business_model=business_model,
        complexity=complexity,
        solo_feasible=solo_feasible,
        min_confidence=min_confidence,
    )


@router.get("/compare")
def compare_opportunities_endpoint(
    ids: str = Query(..., description="Comma-separated opportunity IDs, e.g. 1,2,3"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    parsed_ids = [int(x.strip()) for x in ids.split(",") if x.strip().isdigit()]
    if not parsed_ids:
        raise HTTPException(status_code=422, detail="Provide at least one valid opportunity ID.")
    return compare_opportunities(
        db, owner_user_id=current_user.id, opportunity_ids=parsed_ids
    )


@router.get("/{opportunity_id}")
def get_opportunity_detail_endpoint(
    opportunity_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    detail = get_opportunity_detail(
        db, owner_user_id=current_user.id, opportunity_id=opportunity_id
    )
    if detail is None:
        raise HTTPException(status_code=404, detail="Opportunity not found.")
    return detail


@router.post("/{opportunity_id}/evaluate", dependencies=[Depends(require_csrf)])
def evaluate_opportunity_endpoint(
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
    ev = evaluate_opportunity(db, opportunity=opp)
    return _serialize_evaluation(db, ev)
