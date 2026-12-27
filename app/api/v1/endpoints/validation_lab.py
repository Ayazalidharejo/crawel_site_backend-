from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user, require_csrf
from app.db.session import get_db
from app.models.opportunity import Opportunity
from app.models.user import User
from app.models.validation_experiment import ValidationExperiment
from app.services.validation_lab_service import (
    analyze_opportunity_validation,
    generate_validation_plan,
    list_validation_experiments,
    record_validation_result,
)

router = APIRouter(prefix="/validation-lab", tags=["validation-lab"])


class RecordResultPayload(BaseModel):
    outcome: str = Field(default="inconclusive")
    actual_notes: str = Field(..., min_length=5, max_length=4000)
    problem_confirmed: bool | None = None
    willingness_to_pay_confirmed: bool | None = None
    participants_count: int | None = Field(default=None, ge=0)
    key_objections: list[str] = Field(default_factory=list)
    contradicting_evidence_notes: str | None = None
    recommendation: str = Field(default="gather_more_evidence")


@router.post("/opportunities/{opportunity_id}/plan", dependencies=[Depends(require_csrf)])
def generate_validation_plan_endpoint(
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
    exps = generate_validation_plan(db, owner_user_id=current_user.id, opportunity=opp)
    return {
        "opportunity_id": opp.id,
        "opportunity_status": opp.status,
        "experiments_created": len(exps),
        "is_hypothetical_plan": True,
        "experiments": [
            {"id": e.id, "experiment_type": e.experiment_type, "title": e.title, "status": e.status}
            for e in exps
        ],
    }


@router.get("/experiments")
def list_experiments_endpoint(
    opportunity_id: int | None = Query(default=None),
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return list_validation_experiments(
        db, owner_user_id=current_user.id, opportunity_id=opportunity_id, page=page, limit=limit
    )


@router.post("/experiments/{experiment_id}/results", dependencies=[Depends(require_csrf)])
def record_result_endpoint(
    experiment_id: int,
    payload: RecordResultPayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    exp = db.scalar(
        select(ValidationExperiment).where(
            ValidationExperiment.id == experiment_id,
            ValidationExperiment.owner_user_id == current_user.id,
        )
    )
    if exp is None:
        raise HTTPException(status_code=404, detail="Validation experiment not found.")
    try:
        res = record_validation_result(
            db,
            owner_user_id=current_user.id,
            experiment=exp,
            outcome=payload.outcome,
            actual_notes=payload.actual_notes,
            problem_confirmed=payload.problem_confirmed,
            willingness_to_pay_confirmed=payload.willingness_to_pay_confirmed,
            participants_count=payload.participants_count,
            key_objections=payload.key_objections,
            contradicting_evidence_notes=payload.contradicting_evidence_notes,
            recommendation=payload.recommendation,
        )
        return {"id": res.id, "outcome": res.outcome, "recommendation": res.recommendation}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/opportunities/{opportunity_id}/analysis")
def get_validation_analysis_endpoint(
    opportunity_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return analyze_opportunity_validation(
        db, owner_user_id=current_user.id, opportunity_id=opportunity_id
    )
