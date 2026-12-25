import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.dependencies import (
    get_current_user,
    require_csrf,
    require_website_owner,
)
from app.db.session import get_db
from app.schemas.job import JobCreate
from app.services.job_service import (
    cancel_job,
    get_job,
    list_jobs,
    start_job,
)


logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/websites/{website_id}/jobs",
    tags=["Background Jobs"],
    dependencies=[
        Depends(get_current_user),
        Depends(require_csrf),
        Depends(require_website_owner),
    ],
)


@router.post("", status_code=status.HTTP_202_ACCEPTED)
def create_website_job(
    website_id: int,
    payload: JobCreate,
    response: Response,
    db: Session = Depends(get_db),
):
    try:
        result = start_job(db, website_id, payload.job_type)
        if not result["created"]:
            response.status_code = status.HTTP_200_OK
        return result["job"]
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except IntegrityError as exc:
        logger.exception("Could not create website background job.")
        raise HTTPException(
            status_code=409,
            detail="An active job already exists for this website.",
        ) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("")
def get_website_jobs(
    website_id: int,
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
):
    try:
        return list_jobs(db, website_id, page, limit)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/{job_id}")
def get_website_job(
    website_id: int,
    job_id: int,
    db: Session = Depends(get_db),
):
    try:
        return get_job(db, website_id, job_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{job_id}/cancel")
def cancel_website_job(
    website_id: int,
    job_id: int,
    db: Session = Depends(get_db),
):
    try:
        return cancel_job(db, website_id, job_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
