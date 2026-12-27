import hashlib
import logging
import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote_plus

import httpx
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.models.customer_feedback import CustomerFeedback
from app.models.pain_point import (
    ALLOWED_OPPORTUNITY_SIZES,
    ALLOWED_PAIN_CATEGORIES,
    PainPoint,
)
from app.services.evidence_service import (
    record_claim,
    record_evidence,
    sanitize_untrusted_text,
)

logger = logging.getLogger(__name__)


def _classify_pain_category(text: str) -> str:
    low = text.lower()
    if any(k in low for k in ("alternative to", "looking for an alternative", "replace ", "switched from")):
        return "alternative_request"
    if any(k in low for k in ("too expensive", "overpriced", "pricing is crazy", "costs too much", "cheaper")):
        return "expensive"
    if any(k in low for k in ("missing feature", "wish it had", "doesn't support", "no support for", "feature request")):
        return "missing_feature"
    if any(k in low for k in ("manual", "repetitive", "copy paste", "spreadsheet", "hours every week")):
        return "manual_task"
    if any(k in low for k in ("integration", "doesn't integrate", "no api", "webhook", "sync")):
        return "poor_integration"
    if any(k in low for k in ("confusing", "clunky", "hard to use", "terrible ux", "painful workflow")):
        return "difficult_workflow"
    return "complaint"


def _infer_severity(text: str) -> str:
    low = text.lower()
    if any(k in low for k in ("broken", "unusable", "critical", "blocking", "lost data", "dealbreaker")):
        return "high"
    if any(k in low for k in ("annoying", "frustrating", "expensive", "slow", "painful")):
        return "medium"
    return "low"


def _normalize_pain_key(topic: str, category: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", topic.lower().strip()).strip("-")[:120] or "general"
    return f"{slug}:{category}"


def _feedback_hash(source_url: str, raw_text: str) -> str:
    return hashlib.sha256(f"{source_url.strip().lower()}||{raw_text.strip()}".encode("utf-8")).hexdigest()


def record_public_feedback_item(
    db: Session,
    *,
    owner_user_id: int,
    topic: str,
    source_platform: str,
    source_url: str,
    raw_text: str,
    author_handle: str | None = None,
    published_at: datetime | None = None,
    industry: str | None = None,
    opportunity_size_hint: str = "unknown",
    product_id: int | None = None,
) -> dict[str, Any]:
    """
    Idempotently store a single public customer feedback item, sanitize untrusted instructions,
    create traceable EvidenceSource, and attach/update the corresponding PainPoint.
    """
    if opportunity_size_hint not in ALLOWED_OPPORTUNITY_SIZES:
        opportunity_size_hint = "unknown"

    raw_clean = (raw_text or "").strip()[:6000]
    if not raw_clean:
        return {"created_feedback": False, "created_pain_point": False}

    chash = _feedback_hash(source_url, raw_clean)
    existing_fb = db.scalar(
        select(CustomerFeedback).where(
            CustomerFeedback.owner_user_id == owner_user_id,
            CustomerFeedback.content_hash == chash,
        )
    )
    if existing_fb is not None:
        return {
            "created_feedback": False,
            "created_pain_point": False,
            "feedback_id": existing_fb.id,
            "pain_point_id": existing_fb.pain_point_id,
        }

    sanitized, contains_untrusted = sanitize_untrusted_text(raw_clean)
    category = _classify_pain_category(sanitized)
    if category not in ALLOWED_PAIN_CATEGORIES:
        category = "complaint"
    severity = _infer_severity(sanitized)

    ev, _ = record_evidence(
        db,
        owner_user_id=owner_user_id,
        source_name=f"{source_platform}: {topic}",
        raw_excerpt=raw_clean,
        source_url=source_url,
        source_type="public_discussion",
        publication_date=published_at,
        product_id=product_id,
        reliability_score=0.65,
        verification_status="VERIFIED FACT",
    )

    pain_key = _normalize_pain_key(topic, category)
    pain = db.scalar(
        select(PainPoint).where(
            PainPoint.owner_user_id == owner_user_id,
            PainPoint.canonical_key == pain_key,
        )
    )
    now = datetime.now(timezone.utc)
    created_pain = False

    if pain is None:
        pain = PainPoint(
            owner_user_id=owner_user_id,
            canonical_key=pain_key,
            problem_description=f"Recurring {category.replace('_', ' ')} reported around '{topic}': {sanitized[:320]}",
            category=category,
            industry=industry,
            opportunity_size_hint=opportunity_size_hint,
            mention_count=1,
            estimated_unique_sources=1,
            severity=severity,
            supporting_evidence_id=ev.id,
            product_id=product_id,
            confidence=0.6,
            verification_status="INFERRED",
            first_seen_at=now,
            last_seen_at=now,
        )
        db.add(pain)
        db.flush()
        created_pain = True
    else:
        # Increment mention_count (explicitly NOT unique customer count).
        pain.mention_count += 1
        pain.estimated_unique_sources += 1
        pain.last_seen_at = now
        if severity == "high":
            pain.severity = "high"

    fb = CustomerFeedback(
        owner_user_id=owner_user_id,
        content_hash=chash,
        source_platform=source_platform[:64],
        source_url=source_url[:2048],
        author_handle=author_handle[:120] if author_handle else None,
        published_at=published_at,
        collected_at=now,
        raw_text=raw_clean,
        sanitized_text=sanitized,
        contains_untrusted_instructions=contains_untrusted,
        pain_point_id=pain.id,
        product_id=product_id,
        evidence_source_id=ev.id,
    )
    db.add(fb)
    db.flush()

    record_claim(
        db,
        owner_user_id=owner_user_id,
        claim_key=f"pain:{pain.id}",
        claim_text=pain.problem_description,
        classification="INFERRED",
        confidence=pain.confidence,
        evidence_source_id=ev.id,
        stance="supporting",
        product_id=product_id,
    )

    return {
        "created_feedback": True,
        "created_pain_point": created_pain,
        "feedback_id": fb.id,
        "pain_point_id": pain.id,
    }


def discover_public_pain_points(
    db: Session,
    *,
    owner_user_id: int,
    topic: str,
    industry: str | None = None,
    opportunity_size_hint: str = "unknown",
    max_per_source: int = 8,
) -> dict[str, Any]:
    """
    Collect permitted public discussions from Hacker News Algolia API and GitHub Public Issues
    for any topic/industry (software, local business, healthcare, e-commerce, etc.).
    Handles rate limits and network failures gracefully without crashing.
    """
    q = topic.strip()
    if not q:
        return {"topic": "", "collected_feedback": 0, "new_pain_points": 0, "errors": ["Empty topic"]}

    safe_max = max(1, min(15, max_per_source))
    collected = 0
    new_pains = 0
    errors: list[str] = []

    with httpx.Client(
        timeout=8.0,
        follow_redirects=True,
        headers={"User-Agent": "GetIdea-Research-Bot/1.0"},
    ) as client:
        # Source 1: Hacker News Algolia Public Search API
        try:
            hn_resp = client.get(
                f"https://hn.algolia.com/api/v1/search?query={quote_plus(q + ' alternative OR problem OR expensive')}&hitsPerPage={safe_max}"
            )
            if hn_resp.status_code == 200:
                for hit in hn_resp.json().get("hits", []):
                    title = str(hit.get("title") or hit.get("story_title") or "").strip()
                    comment = str(hit.get("comment_text") or "").strip()
                    raw_text = f"{title} — {comment}" if comment else title
                    obj_id = hit.get("objectID")
                    url = f"https://news.ycombinator.com/item?id={obj_id}" if obj_id else ""
                    if raw_text and url:
                        res = record_public_feedback_item(
                            db,
                            owner_user_id=owner_user_id,
                            topic=q,
                            source_platform="hacker_news",
                            source_url=url,
                            raw_text=raw_text,
                            author_handle=str(hit.get("author") or "") or None,
                            industry=industry,
                            opportunity_size_hint=opportunity_size_hint,
                        )
                        if res["created_feedback"]:
                            collected += 1
                        if res["created_pain_point"]:
                            new_pains += 1
            else:
                errors.append(f"HN API returned HTTP {hn_resp.status_code}")
        except Exception as exc:
            logger.warning("HN pain-point discovery failed for %s: %s", q, exc)
            errors.append(f"HN fetch error: {exc}")

        # Source 2: GitHub Public Issues Search API (feature requests / complaints)
        try:
            gh_resp = client.get(
                f"https://api.github.com/search/issues?q={quote_plus(q)}+is:issue+is:open&sort=comments&per_page={safe_max}",
                headers={"Accept": "application/vnd.github+json", "User-Agent": "GetIdea-Research-Bot/1.0"},
            )
            if gh_resp.status_code == 200:
                for issue in gh_resp.json().get("items", []):
                    title = str(issue.get("title") or "").strip()
                    body = str(issue.get("body") or "")[:600].strip()
                    url = str(issue.get("html_url") or "").strip()
                    user_obj = issue.get("user") if isinstance(issue.get("user"), dict) else {}
                    if title and url:
                        res = record_public_feedback_item(
                            db,
                            owner_user_id=owner_user_id,
                            topic=q,
                            source_platform="github_issues",
                            source_url=url,
                            raw_text=f"{title}: {body}" if body else title,
                            author_handle=str(user_obj.get("login") or "") or None,
                            industry=industry,
                            opportunity_size_hint=opportunity_size_hint,
                        )
                        if res["created_feedback"]:
                            collected += 1
                        if res["created_pain_point"]:
                            new_pains += 1
            elif gh_resp.status_code == 403:
                errors.append("GitHub API rate limit reached (HTTP 403); skipped gracefully.")
            else:
                errors.append(f"GitHub Issues API returned HTTP {gh_resp.status_code}")
        except Exception as exc:
            logger.warning("GitHub Issues pain-point discovery failed for %s: %s", q, exc)
            errors.append(f"GitHub fetch error: {exc}")

    db.commit()
    return {
        "topic": q,
        "collected_feedback": collected,
        "new_pain_points": new_pains,
        "errors": errors,
    }


def list_pain_points(
    db: Session,
    *,
    owner_user_id: int,
    page: int = 1,
    limit: int = 20,
    size_filter: str = "ALL",
    category_filter: str = "ALL",
) -> dict[str, Any]:
    safe_page = max(1, page)
    safe_limit = max(1, min(100, limit))
    stmt = select(PainPoint).where(PainPoint.owner_user_id == owner_user_id)
    count_stmt = select(func.count(PainPoint.id)).where(PainPoint.owner_user_id == owner_user_id)

    if size_filter and size_filter != "ALL":
        stmt = stmt.where(PainPoint.opportunity_size_hint == size_filter)
        count_stmt = count_stmt.where(PainPoint.opportunity_size_hint == size_filter)
    if category_filter and category_filter != "ALL":
        stmt = stmt.where(PainPoint.category == category_filter)
        count_stmt = count_stmt.where(PainPoint.category == category_filter)

    total = int(db.scalar(count_stmt) or 0)
    rows = db.scalars(
        stmt.order_by(desc(PainPoint.mention_count), desc(PainPoint.last_seen_at))
        .offset((safe_page - 1) * safe_limit)
        .limit(safe_limit)
    ).all()

    return {
        "items": [
            {
                "id": p.id,
                "problem_description": p.problem_description,
                "category": p.category,
                "industry": p.industry,
                "opportunity_size_hint": p.opportunity_size_hint,
                "affected_segment": p.affected_segment,
                "mention_count": p.mention_count,
                "estimated_unique_sources": p.estimated_unique_sources,
                "severity": p.severity,
                "confidence": p.confidence,
                "verification_status": p.verification_status,
                "last_seen_at": p.last_seen_at.isoformat() if p.last_seen_at else None,
            }
            for p in rows
        ],
        "pagination": {
            "page": safe_page,
            "limit": safe_limit,
            "total": total,
            "total_pages": max(1, (total + safe_limit - 1) // safe_limit),
        },
    }
