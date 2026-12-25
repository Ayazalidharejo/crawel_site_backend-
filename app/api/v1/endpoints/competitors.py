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
from app.schemas.competitor import CompetitorCreate
from app.services.competitor_service import (
    CompetitorNotAssociatedError,
    add_competitor,
    compare_competitors,
    get_competitor_report,
    list_competitors,
    remove_competitor,
)


logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/websites/{website_id}/competitors",
    tags=["Competitors"],
    dependencies=[
        Depends(get_current_user),
        Depends(require_csrf),
        Depends(require_website_owner),
    ],
)


@router.post("", status_code=status.HTTP_201_CREATED)
def create_competitor(
    website_id: int,
    payload: CompetitorCreate,
    response: Response,
    db: Session = Depends(get_db),
):
    """Register or reuse a competitor website and associate it."""

    try:
        result = add_competitor(
            db,
            website_id,
            payload.url,
            payload.name,
            payload.description,
        )
        if not result["created"]:
            response.status_code = status.HTTP_200_OK
        return result
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except IntegrityError as exc:
        logger.exception("Competitor association conflict.")
        raise HTTPException(
            status_code=409,
            detail="The competitor association conflicts with existing data.",
        ) from exc


@router.get("")
def get_competitors(
    website_id: int,
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
):
    try:
        return list_competitors(db, website_id, page, limit)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/compare")
def compare_website_competitors(
    website_id: int,
    competitor_ids: list[int] | None = Query(default=None, max_length=10),
    db: Session = Depends(get_db),
):
    try:
        return compare_competitors(
            db,
            website_id,
            competitor_ids,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/{competitor_website_id}")
def get_competitor_details(
    website_id: int,
    competitor_website_id: int,
    db: Session = Depends(get_db),
):
    try:
        return get_competitor_report(
            db,
            website_id,
            competitor_website_id,
        )
    except CompetitorNotAssociatedError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete(
    "/{competitor_website_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_competitor_association(
    website_id: int,
    competitor_website_id: int,
    db: Session = Depends(get_db),
):
    try:
        remove_competitor(db, website_id, competitor_website_id)
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    except CompetitorNotAssociatedError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
