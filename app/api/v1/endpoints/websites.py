import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.dependencies import (
    get_current_user,
    require_csrf,
    require_website_owner,
)
from app.db.session import get_db
from app.models.user import User
from app.schemas.analysis import (
    AnalysisHistoryResponse,
    AnalysisResponse,
)
from app.schemas.website import WebsiteCreate, WebsiteResponse, WebsiteUpdate
from app.services.seo_service import analyze_website_seo
from app.services.analysis_service import (
    analyze_website,
    get_analysis_by_id,
    get_analysis_history,
)
from app.services.content_service import analyze_website_content
from app.services.feature_service import analyze_website_features
from app.services.job_service import start_job
from app.services.technology_service import analyze_website_technologies
from app.services.website_service import (
    WebsiteAlreadyExistsError,
    create_or_get_website,
    delete_website,
    get_website_by_id,
    get_websites,
    update_website,
)
from app.services.website_structure_service import analyze_website_structure


# Configure logging for website-related API errors.
logger = logging.getLogger(__name__)


# Create a dedicated router for website management.
router = APIRouter(
    prefix="/websites",
    tags=["Websites"],
    dependencies=[Depends(get_current_user), Depends(require_csrf)],
)


# ============================================================
# 1. REGISTER WEBSITE
# ============================================================

@router.post(
    "",
    response_model=WebsiteResponse,
    status_code=status.HTTP_201_CREATED,
)
def register_website(
    payload: WebsiteCreate,
    response: Response,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Register a new website or return an existing website.
    """

    try:
        website, created = create_or_get_website(
            db,
            payload.url,
            current_user.id,
        )

        # Existing records return HTTP 200 instead of HTTP 201.
        if not created:
            response.status_code = status.HTTP_200_OK

        return website

    except ValueError as exc:
        if isinstance(exc, WebsiteAlreadyExistsError):
            raise HTTPException(
                status_code=409,
                detail=str(exc),
            ) from exc
        raise HTTPException(
            status_code=422,
            detail=str(exc),
        ) from exc


# ============================================================
# 2. LIST WEBSITES
# ============================================================

@router.get("")
def list_websites(
    page: int = Query(1, ge=1),
    limit: int = Query(10, ge=1, le=100),
    search: str | None = Query(None, max_length=255),
    website_status: str | None = Query(None, alias="status"),
    sort_by: Literal["created_at", "updated_at", "domain", "status"] = Query(
        "created_at"
    ),
    sort_order: Literal["asc", "desc"] = Query("desc"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Return a paginated list of websites with optional filters.
    """

    try:
        return get_websites(
            db=db,
            owner_user_id=current_user.id,
            page=page,
            limit=limit,
            search=search,
            status=website_status,
            sort_by=sort_by,
            sort_order=sort_order,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=str(exc),
        ) from exc


# ============================================================
# 3. GET WEBSITE DETAILS
# ============================================================

@router.get(
    "/{website_id}",
    response_model=WebsiteResponse,
    dependencies=[Depends(require_website_owner)],
)
def website_details(
    website_id: int,
    db: Session = Depends(get_db),
):
    """
    Return details of a specific website.
    """

    website = get_website_by_id(db, website_id)

    # Return 404 if the requested website does not exist.
    if website is None:
        raise HTTPException(
            status_code=404,
            detail="Website not found.",
        )

    return website


# ============================================================
# 4. DELETE WEBSITE
# ============================================================

@router.patch(
    "/{website_id}",
    response_model=WebsiteResponse,
    dependencies=[Depends(require_website_owner)],
)
def edit_website(
    website_id: int,
    payload: WebsiteUpdate,
    db: Session = Depends(get_db),
):
    """Update a website's URL, metadata, or operational status."""

    website = get_website_by_id(db, website_id)
    if website is None:
        raise HTTPException(
            status_code=404,
            detail="Website not found.",
        )

    try:
        return update_website(
            db,
            website,
            payload.model_dump(exclude_unset=True),
        )
    except WebsiteAlreadyExistsError as exc:
        raise HTTPException(
            status_code=409,
            detail=str(exc),
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=str(exc),
        ) from exc


@router.delete(
    "/{website_id}",
    dependencies=[Depends(require_website_owner)],
)
def remove_website(
    website_id: int,
    db: Session = Depends(get_db),
):
    """
    Delete a website and its associated database records.
    """

    website = get_website_by_id(db, website_id)

    if website is None:
        raise HTTPException(
            status_code=404,
            detail="Website not found.",
        )

    delete_website(db, website)

    return {
        "success": True,
        "message": "Website deleted successfully.",
    }


# ============================================================
# 5. CRAWL WEBSITE
# ============================================================

@router.post(
    "/{website_id}/crawl",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_website_owner)],
)
def start_website_crawl(
    website_id: int,
    response: Response,
    db: Session = Depends(get_db),
):
    """
    Queue a crawl and return its job record without blocking the API worker.
    """
    try:
        result = start_job(db, website_id, "crawl")
        if not result["created"]:
            response.status_code = status.HTTP_200_OK
        return result["job"]
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except IntegrityError as exc:
        logger.exception("Could not create crawl job due to an active job.")
        raise HTTPException(
            status_code=409,
            detail="An active job already exists for this website.",
        ) from exc
    except Exception as exc:
        logger.exception("Could not start website crawl job.")
        raise HTTPException(
            status_code=503,
            detail="The crawl job could not be started.",
        ) from exc


# ============================================================
# 6. DETECT WEBSITE TECHNOLOGIES
# ============================================================

@router.post(
    "/{website_id}/technologies",
    dependencies=[Depends(require_website_owner)],
)
def scan_website_technologies(
    website_id: int,
    db: Session = Depends(get_db),
):
    """
    Detect website technologies and save them in the database.
    """

    # Verify that the website exists.
    website = get_website_by_id(db, website_id)

    if website is None:
        raise HTTPException(
            status_code=404,
            detail="Website not found.",
        )

    try:
        # Analyze crawled pages and save detected technologies.
        return analyze_website_technologies(db, website)

    except Exception as exc:
        logger.exception("Website technology detection failed.")

        raise HTTPException(
            status_code=500,
            detail="Technology detection failed.",
        ) from exc


# ============================================================
# 7. DETECT WEBSITE FEATURES
# ============================================================

@router.post(
    "/{website_id}/features",
    dependencies=[Depends(require_website_owner)],
)
def scan_website_features(
    website_id: int,
    db: Session = Depends(get_db),
):
    """
    Detect website features and save them in the database.
    """

    # Verify that the website exists before analysis.
    website = get_website_by_id(db, website_id)

    if website is None:
        raise HTTPException(
            status_code=404,
            detail="Website not found.",
        )

    try:
        # Analyze stored pages and save detected features.
        return analyze_website_features(db, website)

    except Exception as exc:
        logger.exception("Website feature detection failed.")

        raise HTTPException(
            status_code=500,
            detail="Website feature detection failed.",
        ) from exc


# ============================================================
# 8. ANALYZE WEBSITE STRUCTURE
# ============================================================

@router.get(
    "/{website_id}/structure",
    dependencies=[Depends(require_website_owner)],
)
def get_website_structure(
    website_id: int,
    db: Session = Depends(get_db),
):
    """
    Analyze the website's stored page structure and internal links.

    Returns:
    - Total and crawled pages.
    - Homepage information.
    - Internal incoming and outgoing links.
    - Page depth from the homepage.
    - Parent page candidates.
    - Orphan pages.
    - Unreachable pages.
    - URL-based page categories.

    This endpoint reads existing database records.
    It does not start a new crawl or modify stored pages.
    """

    # Find the website before analyzing its structure.
    website = get_website_by_id(db, website_id)

    if website is None:
        raise HTTPException(
            status_code=404,
            detail="Website not found.",
        )

    try:
        # Run the structure analyzer using existing pages and page_links.
        return analyze_website_structure(
            db=db,
            website=website,
        )

    except Exception as exc:
        # Keep technical details in backend logs for debugging.
        logger.exception(
            "Website structure analysis failed for website ID %s.",
            website_id,
        )

        # Return a safe API error to the client.
        raise HTTPException(
            status_code=500,
            detail="Website structure analysis failed. Check backend logs.",
        ) from exc

@router.post(
    "/{website_id}/analyze",
    response_model=AnalysisResponse,
    dependencies=[Depends(require_website_owner)],
)
def analyze_website_endpoint(
    website_id: int,
    db: Session = Depends(get_db),
):
    """
    Run a consolidated analysis for a registered website.

    Existing crawled pages, technologies, features and
    website structure are combined into one saved report.
    """

    try:
        return analyze_website(
            db=db,
            website_id=website_id,
        )

    except ValueError as exc:
        # Return 404 when the requested website does not exist.
        raise HTTPException(
            status_code=404,
            detail=str(exc),
        )

    except Exception:
        # Keep internal exception details in backend logs.
        logger.exception(
            "Website analysis endpoint failed for website_id=%s",
            website_id,
        )

        raise HTTPException(
            status_code=500,
            detail="Website analysis failed. Check backend logs.",
        )


@router.get(
    "/{website_id}/analyses",
    response_model=AnalysisHistoryResponse,
    dependencies=[Depends(require_website_owner)],
)
def get_website_analysis_history(
    website_id: int,
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
):
    """
    Return paginated historical analyses for a website.
    """

    try:
        return get_analysis_history(
            db=db,
            website_id=website_id,
            page=page,
            limit=limit,
        )

    except ValueError as exc:
        raise HTTPException(
            status_code=404,
            detail=str(exc),
        )


@router.get(
    "/{website_id}/analyses/{analysis_id}",
    dependencies=[Depends(require_website_owner)],
)
def get_website_analysis_detail(
    website_id: int,
    analysis_id: int,
    db: Session = Depends(get_db),
):
    """
    Return the complete findings of a specific analysis.
    """

    try:
        return get_analysis_by_id(
            db=db,
            website_id=website_id,
            analysis_id=analysis_id,
        )

    except ValueError as exc:
        raise HTTPException(
            status_code=404,
            detail=str(exc),
        )

    except Exception:
        logger.exception(
            "Failed to retrieve analysis %s for website %s",
            analysis_id,
            website_id,
        )

        raise HTTPException(
            status_code=500,
            detail="Unable to retrieve analysis.",
        )
# ============================================================
# 11. ANALYZE WEBSITE SEO
# ============================================================

@router.get(
    "/{website_id}/seo",
    dependencies=[Depends(require_website_owner)],
)
def get_website_seo_analysis(
    website_id: int,
    db: Session = Depends(get_db),
):
    """
    Generate an SEO report using previously crawled page data.

    This endpoint does not send additional HTTP requests.
    It analyzes the SEO metadata already stored in PostgreSQL.
    """

    try:
        # Generate SEO analysis for all successfully crawled pages.
        return analyze_website_seo(
            db=db,
            website_id=website_id,
        )

    except ValueError as exc:
        # Return 404 when the requested website does not exist.
        raise HTTPException(
            status_code=404,
            detail=str(exc),
        ) from exc

    except Exception as exc:
        # Keep internal errors in backend logs for debugging.
        logger.exception(
            "Website SEO analysis failed for website ID %s.",
            website_id,
        )

        raise HTTPException(
            status_code=500,
            detail="Website SEO analysis failed. Check backend logs.",
        ) from exc


@router.get(
    "/{website_id}/content",
    dependencies=[Depends(require_website_owner)],
)
def get_website_content_analysis(
    website_id: int,
    db: Session = Depends(get_db),
):
    """Analyze content already stored from crawled pages."""

    try:
        return analyze_website_content(db, website_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=404,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        logger.exception(
            "Website content analysis failed for website ID %s.",
            website_id,
        )
        raise HTTPException(
            status_code=500,
            detail="Website content analysis failed. Check backend logs.",
        ) from exc