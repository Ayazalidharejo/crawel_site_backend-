from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.dependencies import (
    get_current_user,
    require_csrf,
    require_website_owner,
)
from app.db.session import get_db
from app.services.analysis_service import compare_analysis_versions


router = APIRouter(
    tags=["Analysis History"],
    dependencies=[
        Depends(get_current_user),
        Depends(require_csrf),
        Depends(require_website_owner),
    ],
)


@router.get("/websites/{website_id}/analyses/compare")
def compare_analysis_history(
    website_id: int,
    from_version: int = Query(..., ge=1),
    to_version: int = Query(..., ge=1),
    db: Session = Depends(get_db),
):
    """Compare two saved analysis versions without altering either report."""

    try:
        return compare_analysis_versions(
            db,
            website_id,
            from_version,
            to_version,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
