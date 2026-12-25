import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Literal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.models.analysis_job import AnalysisJob
from app.models.website import Website
from app.services.analysis_service import analyze_website
from app.services.crawler_service import (
    MAX_PAGES_PER_CRAWL,
    crawl_website,
)


logger = logging.getLogger(__name__)

JobType = Literal["crawl", "analysis", "full"]
MAX_WORKERS = 2
MAX_QUEUED_JOBS = 50

_executor = ThreadPoolExecutor(
    max_workers=MAX_WORKERS,
    thread_name_prefix="get-idea-job",
)


def _serialize_job(job: AnalysisJob) -> dict[str, Any]:
    return {
        "id": job.id,
        "website_id": job.website_id,
        "job_type": job.job_type,
        "status": job.status,
        "progress": job.progress,
        "progress_message": job.progress_message,
        "pages_discovered": job.pages_discovered,
        "pages_processed": job.pages_processed,
        "pages_failed": job.pages_failed,
        "pages_skipped": job.pages_skipped,
        "cancel_requested": job.cancel_requested,
        "result": job.result,
        "error_message": job.error_message,
        "created_at": (
            job.created_at.isoformat() if job.created_at is not None else None
        ),
        "started_at": (
            job.started_at.isoformat() if job.started_at is not None else None
        ),
        "completed_at": (
            job.completed_at.isoformat()
            if job.completed_at is not None
            else None
        ),
    }


def start_job(
    db: Session,
    website_id: int,
    job_type: JobType,
) -> dict[str, Any]:
    """Persist a job and enqueue it on a bounded worker pool."""

    website = db.scalar(
        select(Website)
        .where(Website.id == website_id)
        .with_for_update()
    )
    if website is None:
        raise LookupError("Website not found.")

    active_job = db.scalar(
        select(AnalysisJob).where(
            AnalysisJob.active_website_id == website_id
        )
    )
    if active_job is not None:
        return {
            "created": False,
            "job": _serialize_job(active_job),
        }

    queued_count = db.scalar(
        select(func.count(AnalysisJob.id)).where(
            AnalysisJob.status == "queued"
        )
    ) or 0
    if queued_count >= MAX_QUEUED_JOBS:
        raise ValueError("The job queue is full. Try again later.")

    job = AnalysisJob(
        website_id=website_id,
        active_website_id=website_id,
        job_type=job_type,
        status="queued",
        progress_message="Waiting for a worker",
    )
    db.add(job)

    try:
        db.commit()
        db.refresh(job)
    except IntegrityError:
        db.rollback()
        active_job = db.scalar(
            select(AnalysisJob).where(
                AnalysisJob.active_website_id == website_id
            )
        )
        if active_job is not None:
            return {
                "created": False,
                "job": _serialize_job(active_job),
            }
        raise

    try:
        _executor.submit(_run_job, job.id)
    except RuntimeError as exc:
        job.status = "failed"
        job.active_website_id = None
        job.progress_message = "Job worker is unavailable"
        job.error_message = "The job worker could not accept this job."
        job.completed_at = datetime.now(timezone.utc)
        db.commit()
        raise RuntimeError("The job worker is unavailable.") from exc

    return {
        "created": True,
        "job": _serialize_job(job),
    }


def _set_progress(
    db: Session,
    job_id: int,
    values: dict[str, Any],
) -> None:
    job = db.get(AnalysisJob, job_id)
    if job is None or job.status != "running":
        return

    job.pages_discovered = max(
        job.pages_discovered,
        values["pages_discovered"],
    )
    job.pages_processed = values["pages_processed"]
    job.pages_failed = values["pages_failed"]
    job.pages_skipped = values["pages_skipped"]
    job.progress = max(job.progress, values["progress"])
    job.progress_message = values["progress_message"]
    db.commit()


def _cancel_requested(db: Session, job_id: int) -> bool:
    requested = bool(
        db.scalar(
            select(AnalysisJob.cancel_requested).where(
                AnalysisJob.id == job_id
            )
        )
    )
    # Release the read transaction so cancellation updates are not blocked
    # by SQLite in tests or other databases with coarse-grained locking.
    db.rollback()
    return requested


def _finish_cancelled(
    db: Session,
    job_id: int,
    result: dict[str, Any] | None = None,
) -> None:
    job = db.get(AnalysisJob, job_id)
    if job is None:
        return
    job.status = "cancelled"
    job.active_website_id = None
    job.progress_message = "Cancelled"
    job.result = result
    job.completed_at = datetime.now(timezone.utc)
    db.commit()


def _run_job(job_id: int) -> None:
    db = SessionLocal()
    try:
        job = db.get(AnalysisJob, job_id)
        if job is None or job.status != "queued":
            return

        website = db.get(Website, job.website_id)
        if website is None:
            raise LookupError("Website not found.")

        job.status = "running"
        job.started_at = datetime.now(timezone.utc)
        job.progress = 1
        job.progress_message = "Starting job"
        db.commit()

        result: dict[str, Any] = {}
        if job.job_type in {"crawl", "full"}:
            job.progress_message = "Crawling website pages"
            db.commit()
            crawl_result = crawl_website(
                db,
                website,
                progress_callback=lambda values: _set_progress(
                    db,
                    job_id,
                    values,
                ),
                cancel_check=lambda: _cancel_requested(db, job_id),
            )
            result["crawl"] = {
                key: crawl_result.get(key)
                for key in (
                    "crawl_id",
                    "pages_discovered",
                    "pages_processed",
                    "pages_failed",
                    "pages_skipped",
                    "pages_remaining",
                    "cancelled",
                    "errors",
                    "robots_status",
                    "robots_disallowed_urls",
                    "sitemap",
                )
            }

            if crawl_result.get("cancelled"):
                _finish_cancelled(db, job_id, result)
                return

            if job.job_type == "full" and _cancel_requested(db, job_id):
                _finish_cancelled(db, job_id, result)
                return

        if job.job_type in {"analysis", "full"}:
            job = db.get(AnalysisJob, job_id)
            if job is None:
                return
            job.progress = max(job.progress, 95)
            job.progress_message = "Analyzing saved website data"
            db.commit()
            analysis_result = analyze_website(db, website.id)
            result["analysis"] = {
                "analysis_id": analysis_result["analysis_id"],
                "version": analysis_result["version"],
                "summary": analysis_result["summary"],
            }

        job = db.get(AnalysisJob, job_id)
        if job is None:
            return
        job.status = "completed"
        job.active_website_id = None
        job.progress = 100
        job.progress_message = "Completed"
        job.result = result
        if job.pages_failed:
            job.error_message = (
                f"{job.pages_failed} page(s) failed during crawl; "
                "see the crawl history for details."
            )
        job.completed_at = datetime.now(timezone.utc)
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Background job failed: job_id=%s", job_id)
        job = db.get(AnalysisJob, job_id)
        if job is not None:
            job.status = "failed"
            job.active_website_id = None
            job.progress_message = "Job failed"
            job.error_message = "The job failed. Check backend logs."
            job.completed_at = datetime.now(timezone.utc)
            db.commit()
    finally:
        db.close()


def get_job(
    db: Session,
    website_id: int,
    job_id: int,
) -> dict[str, Any]:
    job = db.scalar(
        select(AnalysisJob).where(
            AnalysisJob.id == job_id,
            AnalysisJob.website_id == website_id,
        )
    )
    if job is None:
        raise LookupError("Job not found.")
    return _serialize_job(job)


def list_jobs(
    db: Session,
    website_id: int,
    page: int = 1,
    limit: int = 20,
) -> dict[str, Any]:
    if page < 1:
        raise ValueError("Page must be greater than or equal to 1.")
    if not 1 <= limit <= 100:
        raise ValueError("Limit must be between 1 and 100.")
    if db.get(Website, website_id) is None:
        raise LookupError("Website not found.")

    total = db.scalar(
        select(func.count(AnalysisJob.id)).where(
            AnalysisJob.website_id == website_id
        )
    ) or 0
    jobs = db.scalars(
        select(AnalysisJob)
        .where(AnalysisJob.website_id == website_id)
        .order_by(AnalysisJob.created_at.desc(), AnalysisJob.id.desc())
        .offset((page - 1) * limit)
        .limit(limit)
    ).all()
    return {
        "items": [_serialize_job(job) for job in jobs],
        "total": total,
        "page": page,
        "limit": limit,
        "total_pages": (total + limit - 1) // limit,
    }


def cancel_job(
    db: Session,
    website_id: int,
    job_id: int,
) -> dict[str, Any]:
    job = db.scalar(
        select(AnalysisJob)
        .where(
            AnalysisJob.id == job_id,
            AnalysisJob.website_id == website_id,
        )
        .with_for_update()
    )
    if job is None:
        raise LookupError("Job not found.")
    if job.status in {"completed", "failed", "cancelled"}:
        raise ValueError("Only queued or running jobs can be cancelled.")

    if job.status == "queued":
        job.status = "cancelled"
        job.active_website_id = None
        job.cancel_requested = True
        job.progress_message = "Cancelled before execution"
        job.completed_at = datetime.now(timezone.utc)
        db.commit()
        return _serialize_job(job)

    if (
        job.job_type == "analysis"
        or job.progress_message != "Crawling website pages"
    ):
        raise ValueError(
            "Cancellation is supported only during the crawl phase."
        )

    job.cancel_requested = True
    job.progress_message = "Cancellation requested"
    db.commit()
    return _serialize_job(job)


def recover_interrupted_jobs() -> None:
    """Mark persisted jobs interrupted by a single-process restart as failed."""

    db = SessionLocal()
    try:
        interrupted = db.scalars(
            select(AnalysisJob).where(
                AnalysisJob.status.in_(("queued", "running"))
            )
        ).all()
        for job in interrupted:
            job.status = "failed"
            job.active_website_id = None
            job.progress_message = "Worker restarted"
            job.error_message = (
                "The worker stopped before this job completed; start it again."
            )
            job.completed_at = datetime.now(timezone.utc)
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Could not recover interrupted jobs.")
        raise
    finally:
        db.close()


def shutdown_job_executor() -> None:
    _executor.shutdown(wait=False, cancel_futures=True)
