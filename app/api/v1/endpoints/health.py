import logging

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.db.session import get_db


# Create a logger for health-check operations.
logger = logging.getLogger(__name__)

# All health-related endpoints live under this router.
router = APIRouter(tags=["Health"])


@router.get("/health")
async def health_check():
    """
    Check whether the FastAPI application is running.
    This endpoint does not require a database connection.
    """
    return {
        "success": True,
        "status": "healthy",
    }


@router.get("/health/database")
def database_health(db: Session = Depends(get_db)):
    """
    Check whether the backend can communicate with PostgreSQL.
    """
    try:
        # Run a lightweight query without changing database data.
        db.execute(text("SELECT 1"))

        return {
            "success": True,
            "database": "connected",
            "message": "PostgreSQL connection is working.",
        }

    except SQLAlchemyError:
        # Keep technical database details in backend logs.
        logger.exception("PostgreSQL database connection failed.")

        raise HTTPException(
            status_code=503,
            detail="Database connection is unavailable. Check backend logs.",
        )