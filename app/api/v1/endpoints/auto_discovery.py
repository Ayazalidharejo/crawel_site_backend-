import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.dependencies import get_current_user, require_csrf
from app.db.session import SessionLocal
from app.models.analysis_job import AnalysisJob
from app.models.user import User
from app.models.website import Website
from app.services.ai_breakdown_service import (
    generate_ai_business_breakdown,
    generate_master_idea_blueprint,
)
from app.services.auto_discovery_service import (
    DOMAIN_AGE_CACHE_FILE,
    TECH_CACHE_FILE,
    TRANCO_CACHE_FILE,
    _DOMAIN_AGE_CACHE,
    _TECH_CACHE,
    _TRANCO_CACHE,
    _save_domain_age_cache,
    _save_tech_cache,
    _save_tranco_cache,
    auto_discovery_engine,
)
from app.services.trends_service import get_keyword_demand
from app.services.website_service import normalize_website_url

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


@router.get("/live-jobs")
def get_auto_discovery_live_jobs(
    current_user: User = Depends(get_current_user),
):
    """Single-query active + recent completed jobs for the Real-Time Live Scanner (works at 3,000+ sites)."""
    from sqlalchemy import desc

    db = SessionLocal()
    try:
        active_rows = db.execute(
            select(AnalysisJob, Website.domain)
            .join(Website, Website.id == AnalysisJob.website_id)
            .where(
                Website.owner_user_id == current_user.id,
                AnalysisJob.status.in_(["running", "queued"]),
            )
            .order_by(desc(AnalysisJob.created_at))
            .limit(10)
        ).all()

        completed_rows = db.execute(
            select(AnalysisJob, Website.domain)
            .join(Website, Website.id == AnalysisJob.website_id)
            .where(
                Website.owner_user_id == current_user.id,
                AnalysisJob.status == "completed",
            )
            .order_by(desc(AnalysisJob.completed_at), desc(AnalysisJob.created_at))
            .limit(6)
        ).all()

        def _fmt(j: AnalysisJob, dom: str) -> dict[str, Any]:
            return {
                "id": j.id,
                "website_id": j.website_id,
                "domain": dom,
                "job_type": j.job_type,
                "status": j.status,
                "progress": j.progress,
                "progress_message": j.progress_message,
                "pages_discovered": j.pages_discovered,
                "pages_processed": j.pages_processed,
                "pages_failed": j.pages_failed,
                "started_at": j.started_at.isoformat() if j.started_at else None,
                "completed_at": j.completed_at.isoformat() if j.completed_at else None,
                "created_at": j.created_at.isoformat() if j.created_at else None,
            }

        return [_fmt(j, dom) for j, dom in [*active_rows, *completed_rows]]
    finally:
        db.close()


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
    page: int = 1,
    limit: int = 20,
    search: str = "",
    category: str = "ALL",
    monetization: str = "ALL",
    current_user: User = Depends(get_current_user),
):
    safe_page = max(1, page)
    safe_limit = max(1, min(100, limit))
    full = auto_discovery_engine.get_market_insights(user_id=current_user.id)
    all_sites = full.get("sites", [])

    q = search.strip().lower()
    filtered = []
    for s in all_sites:
        if category and category != "ALL" and s.get("category") != category:
            continue
        if monetization and monetization != "ALL" and s.get("monetization") != monetization:
            continue
        if q:
            haystack = f"{s.get('domain', '')} {s.get('name', '')} {' '.join(s.get('frameworks', []))}".lower()
            if q not in haystack:
                continue
        filtered.append(s)

    total_filtered = len(filtered)
    total_pages = max(1, (total_filtered + safe_limit - 1) // safe_limit)
    clamped_page = min(safe_page, total_pages)
    start = (clamped_page - 1) * safe_limit
    end = start + safe_limit

    return {
        **full,
        "sites": filtered[start:end],
        "pagination": {
            "page": clamped_page,
            "limit": safe_limit,
            "total": total_filtered,
            "total_pages": total_pages,
        },
    }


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


class BackupImportPayload(BaseModel):
    websites: list[dict[str, Any]] = Field(default_factory=list)
    caches: dict[str, Any] = Field(default_factory=dict)


@router.get("/backup/export")
def export_full_backup(current_user: User = Depends(get_current_user)):
    """One-click clean JSON backup of all websites + enriched insights + caches (easy to restore anytime)."""
    full = auto_discovery_engine.get_market_insights(user_id=current_user.id)
    sites = full.get("sites", [])

    db = SessionLocal()
    try:
        url_by_id = {
            row.id: (row.url, row.description)
            for row in db.execute(
                select(Website.id, Website.url, Website.description).where(
                    Website.owner_user_id == current_user.id
                )
            ).all()
        }
    finally:
        db.close()

    exported_sites = []
    for s in sites:
        url, desc_text = url_by_id.get(s["website_id"], (f"https://{s['domain']}", None))
        exported_sites.append(
            {
                "domain": s["domain"],
                "url": url,
                "name": s.get("name") or s["domain"],
                "description": desc_text,
                "status": s.get("status") or "discovered",
                "category": s.get("category"),
                "monetization": s.get("monetization"),
                "frameworks": s.get("frameworks", []),
                "domain_age": s.get("domain_age"),
                "seo_score": s.get("seo_score"),
                "est_da": s.get("est_da"),
                "search_rank": s.get("search_rank"),
                "est_traffic": s.get("est_traffic"),
                "growth_velocity": s.get("growth_velocity"),
                "opportunity_score": s.get("opportunity_score"),
            }
        )

    now = datetime.now(timezone.utc)
    filename = f"get-idea-backup-{now.strftime('%Y-%m-%d')}.json"
    backup_payload = {
        "version": "1.0",
        "exported_at": now.isoformat(),
        "total_sites": len(exported_sites),
        "websites": exported_sites,
        "caches": {
            "domain_age": dict(_DOMAIN_AGE_CACHE),
            "tech": dict(_TECH_CACHE),
            "tranco": {k: [v[0], v[1]] for k, v in _TRANCO_CACHE.items()},
        },
    }

    # Also save a server-side backup copy on VPS disk
    try:
        backup_dir = Path(__file__).resolve().parents[3] / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        (backup_dir / filename).write_text(
            json.dumps(backup_payload, indent=2, ensure_ascii=False), encoding="utf-8"
        )
    except Exception:
        pass

    return JSONResponse(
        content=backup_payload,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/backup/import", dependencies=[Depends(require_csrf)])
def import_full_backup(
    payload: BackupImportPayload,
    current_user: User = Depends(get_current_user),
):
    """Safely restore websites + caches from a Get Idea JSON backup without creating duplicates."""
    db = SessionLocal()
    added = 0
    skipped = 0
    try:
        existing_domains = set(
            db.scalars(
                select(Website.domain).where(Website.owner_user_id == current_user.id)
            ).all()
        )
        for item in payload.websites:
            raw_url = str(item.get("url") or f"https://{item.get('domain', '')}").strip()
            if not raw_url:
                continue
            try:
                norm_url, dom = normalize_website_url(raw_url)
            except ValueError:
                continue
            if dom in existing_domains:
                skipped += 1
                continue
            existing_domains.add(dom)
            db.add(
                Website(
                    owner_user_id=current_user.id,
                    url=norm_url,
                    domain=dom,
                    name=str(item.get("name") or dom)[:120],
                    description=item.get("description"),
                    status=str(item.get("status") or "discovered"),
                )
            )
            added += 1
        db.commit()
    finally:
        db.close()

    # Merge caches safely
    caches = payload.caches or {}
    if isinstance(caches.get("domain_age"), dict):
        for k, v in caches["domain_age"].items():
            if isinstance(v, str) and v != "Unknown":
                _DOMAIN_AGE_CACHE[str(k)] = v
        _save_domain_age_cache()
    if isinstance(caches.get("tech"), dict):
        for k, v in caches["tech"].items():
            if isinstance(v, list):
                _TECH_CACHE[str(k)] = [str(x) for x in v]
        _save_tech_cache()
    if isinstance(caches.get("tranco"), dict):
        for k, v in caches["tranco"].items():
            if isinstance(v, list) and len(v) == 2:
                _TRANCO_CACHE[str(k)] = (
                    int(v[0]) if isinstance(v[0], int) else None,
                    str(v[1]),
                )
        _save_tranco_cache()

    return {
        "restored_websites": added,
        "skipped_existing": skipped,
        "message": f"Backup restored! {added} new websites added, {skipped} already existed.",
    }
