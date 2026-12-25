import json
import logging
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import desc, select

from app.db.session import SessionLocal
from app.models.analysis_job import AnalysisJob
from app.models.page import Page
from app.models.website import Website

logger = logging.getLogger(__name__)

INCIDENTS_FILE = Path(__file__).resolve().parents[2] / "incident_logs.json"
SLOW_REQUEST_THRESHOLD_MS = 1500.0


class MonitoringService:
    """Persistent observability & incident tracking for API errors, slow requests, failed jobs, and client errors."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.started_at = time.time()
        self.total_requests: int = 0
        self.slow_requests: int = 0
        self.error_requests: int = 0
        self._recent_latencies_ms: list[float] = []
        self.incidents: list[dict[str, Any]] = []
        self._load_incidents()

    def _load_incidents(self) -> None:
        if not INCIDENTS_FILE.exists():
            return
        try:
            data = json.loads(INCIDENTS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                self.incidents = data[:200]
        except Exception as exc:
            logger.warning("Could not load incident logs: %s", exc)

    def _save_incidents(self) -> None:
        try:
            INCIDENTS_FILE.write_text(
                json.dumps(self.incidents[:200], indent=2), encoding="utf-8"
            )
        except Exception as exc:
            logger.warning("Could not save incident logs: %s", exc)

    def record_request(self, path: str, method: str, status_code: int, duration_ms: float) -> None:
        with self._lock:
            self.total_requests += 1
            self._recent_latencies_ms.append(duration_ms)
            if len(self._recent_latencies_ms) > 100:
                self._recent_latencies_ms.pop(0)

            if duration_ms >= SLOW_REQUEST_THRESHOLD_MS:
                self.slow_requests += 1
                self._add_incident_locked(
                    severity="warning",
                    source="API Performance",
                    title=f"Slow request: {method} {path}",
                    reason=f"Took {round(duration_ms)}ms (threshold {int(SLOW_REQUEST_THRESHOLD_MS)}ms). Status {status_code}.",
                )

            if status_code >= 500:
                self.error_requests += 1
                self._add_incident_locked(
                    severity="critical",
                    source="Backend API",
                    title=f"HTTP {status_code} on {method} {path}",
                    reason=f"Server error ({status_code}) after {round(duration_ms)}ms.",
                )

    def record_incident(
        self,
        *,
        severity: str,
        source: str,
        title: str,
        reason: str,
        context: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            return self._add_incident_locked(
                severity=severity,
                source=source,
                title=title,
                reason=reason,
                context=context,
            )

    def _add_incident_locked(
        self,
        *,
        severity: str,
        source: str,
        title: str,
        reason: str,
        context: str | None = None,
    ) -> dict[str, Any]:
        incident = {
            "id": f"INC-{int(time.time() * 1000) % 1000000}",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "severity": severity,
            "source": source,
            "title": title[:160],
            "reason": reason[:500],
            "context": context[:300] if context else None,
            "resolved": False,
        }
        self.incidents.insert(0, incident)
        self.incidents = self.incidents[:200]
        self._save_incidents()
        return incident

    def resolve_incident(self, incident_id: str) -> bool:
        with self._lock:
            for item in self.incidents:
                if item.get("id") == incident_id:
                    item["resolved"] = True
                    self._save_incidents()
                    return True
            return False

    def clear_resolved(self) -> int:
        with self._lock:
            before = len(self.incidents)
            self.incidents = [i for i in self.incidents if not i.get("resolved")]
            self._save_incidents()
            return before - len(self.incidents)

    def get_dashboard(self, user_id: int) -> dict[str, Any]:
        db = SessionLocal()
        try:
            failed_jobs = db.execute(
                select(AnalysisJob, Website.domain)
                .join(Website, Website.id == AnalysisJob.website_id)
                .where(
                    Website.owner_user_id == user_id,
                    (AnalysisJob.status == "failed") | (AnalysisJob.pages_failed > 0),
                )
                .order_by(desc(AnalysisJob.created_at))
                .limit(20)
            ).all()

            job_issues = [
                {
                    "job_id": job.id,
                    "website_id": job.website_id,
                    "domain": domain,
                    "job_type": job.job_type,
                    "status": job.status,
                    "pages_discovered": job.pages_discovered,
                    "pages_processed": job.pages_processed,
                    "pages_failed": job.pages_failed,
                    "error_message": job.error_message
                    or (
                        f"{job.pages_failed} page(s) failed to fetch (timeout, 403/404, or blocked by site)."
                        if job.pages_failed > 0
                        else "Job failed without error details."
                    ),
                    "created_at": job.created_at.isoformat() if job.created_at else None,
                }
                for job, domain in failed_jobs
            ]

            failed_page_rows = db.execute(
                select(Page.url, Page.http_status, Website.domain)
                .join(Website, Website.id == Page.website_id)
                .where(
                    Website.owner_user_id == user_id,
                    Page.http_status >= 400,
                )
                .order_by(desc(Page.id))
                .limit(25)
            ).all()

            failed_urls = [
                {"url": row[0], "status_code": row[1], "domain": row[2]}
                for row in failed_page_rows
            ]
        finally:
            db.close()

        with self._lock:
            avg_ms = (
                round(sum(self._recent_latencies_ms) / len(self._recent_latencies_ms), 1)
                if self._recent_latencies_ms
                else 0.0
            )
            unresolved_count = sum(1 for i in self.incidents if not i.get("resolved"))
            return {
                "uptime_seconds": int(time.time() - self.started_at),
                "total_requests": self.total_requests,
                "slow_requests": self.slow_requests,
                "error_requests": self.error_requests,
                "avg_latency_ms": avg_ms,
                "unresolved_incidents": unresolved_count,
                "incidents": list(self.incidents[:60]),
                "job_issues": job_issues,
                "failed_urls": failed_urls,
            }


monitoring_service = MonitoringService()
