from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.api.dependencies import get_current_user, require_csrf
from app.models.user import User
from app.services.monitoring_service import monitoring_service

router = APIRouter(prefix="/monitoring", tags=["monitoring"])


class ClientErrorReport(BaseModel):
    title: str
    reason: str
    context: str | None = None
    severity: str = "error"


@router.get("/dashboard")
def get_monitoring_dashboard(current_user: User = Depends(get_current_user)):
    return monitoring_service.get_dashboard(user_id=current_user.id)


@router.post("/client-error", dependencies=[Depends(require_csrf)])
def report_client_error(
    payload: ClientErrorReport,
    current_user: User = Depends(get_current_user),
):
    return monitoring_service.record_incident(
        severity=payload.severity,
        source="Frontend UI",
        title=payload.title,
        reason=payload.reason,
        context=payload.context,
    )


@router.post("/incidents/{incident_id}/resolve", dependencies=[Depends(require_csrf)])
def resolve_incident(
    incident_id: str,
    current_user: User = Depends(get_current_user),
):
    resolved = monitoring_service.resolve_incident(incident_id)
    return {"resolved": resolved}


@router.post("/incidents/clear-resolved", dependencies=[Depends(require_csrf)])
def clear_resolved_incidents(current_user: User = Depends(get_current_user)):
    removed = monitoring_service.clear_resolved()
    return {"removed": removed}
