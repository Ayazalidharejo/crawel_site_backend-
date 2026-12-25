from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.dependencies import get_current_user, require_csrf
from app.models.user import User
from app.services.ai_breakdown_service import (
    generate_ai_business_breakdown,
    generate_master_idea_blueprint,
)
from app.services.auto_discovery_service import auto_discovery_engine
from app.services.trends_service import get_keyword_demand

router = APIRouter(prefix="/auto-discovery", tags=["auto-discovery"])


class AutoDiscoveryConfigUpdate(BaseModel):
    enabled: bool | None = None
    interval_minutes: int | None = Field(default=None, ge=1, le=1440)
    selected_categories: list[str] | None = None
    custom_urls: list[str] | None = None


@router.get("/status")
def get_auto_discovery_status(
    current_user: User = Depends(get_current_user),
):
    return auto_discovery_engine.get_status()


@router.patch("/config", dependencies=[Depends(require_csrf)])
def update_auto_discovery_config(
    payload: AutoDiscoveryConfigUpdate,
    current_user: User = Depends(get_current_user),
):
    return auto_discovery_engine.update_config(
        user_id=current_user.id,
        enabled=payload.enabled,
        interval_minutes=payload.interval_minutes,
        selected_categories=payload.selected_categories,
        custom_urls=payload.custom_urls,
    )


@router.post("/run-now", dependencies=[Depends(require_csrf)])
def run_auto_discovery_now(
    current_user: User = Depends(get_current_user),
):
    return auto_discovery_engine.run_cycle(user_id=current_user.id)


@router.get("/insights")
def get_auto_discovery_insights(
    current_user: User = Depends(get_current_user),
):
    return auto_discovery_engine.get_market_insights(user_id=current_user.id)


@router.post("/ai-breakdown/{website_id}", dependencies=[Depends(require_csrf)])
def get_ai_breakdown(
    website_id: int,
    current_user: User = Depends(get_current_user),
):
    try:
        return generate_ai_business_breakdown(
            website_id=website_id, user_id=current_user.id
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/master-idea", dependencies=[Depends(require_csrf)])
def get_master_idea(current_user: User = Depends(get_current_user)):
    try:
        return generate_master_idea_blueprint(user_id=current_user.id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/keyword-demand")
def get_keyword_demand_endpoint(
    q: str = "",
    current_user: User = Depends(get_current_user),
):
    return get_keyword_demand(custom_query=q)
