from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.dependencies import get_current_user, require_csrf
from app.models.user import User
from app.services.idea_agent_service import (
    clear_agent_history,
    get_agent_history,
    overnight_scheduler,
    run_idea_agent_turn,
)

router = APIRouter(prefix="/agent", tags=["agent"])


class AgentChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)


class OvernightConfigRequest(BaseModel):
    enabled: bool
    interval_hours: int = Field(default=6, ge=1, le=24)


@router.get("/history")
def agent_history(current_user: User = Depends(get_current_user)):
    return {
        "history": get_agent_history(user_id=current_user.id),
        "overnight": overnight_scheduler.get_status(),
    }


@router.post("/overnight", dependencies=[Depends(require_csrf)])
def configure_overnight(
    payload: OvernightConfigRequest,
    current_user: User = Depends(get_current_user),
):
    return overnight_scheduler.configure(
        user_id=current_user.id,
        enabled=payload.enabled,
        interval_hours=payload.interval_hours,
    )


@router.post("/chat", dependencies=[Depends(require_csrf)])
def agent_chat(
    payload: AgentChatRequest,
    current_user: User = Depends(get_current_user),
):
    try:
        return run_idea_agent_turn(
            user_id=current_user.id, user_message=payload.message.strip()
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/clear", dependencies=[Depends(require_csrf)])
def agent_clear(current_user: User = Depends(get_current_user)):
    clear_agent_history(user_id=current_user.id)
    return {"cleared": True}
