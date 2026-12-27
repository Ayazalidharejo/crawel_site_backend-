import logging
import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote_plus

import httpx
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.models.competitor_relationship import (
    ALLOWED_COMPETITOR_RELATIONSHIP_TYPES,
    CompetitorRelationship,
)
from app.models.market_demand_signal import (
    ALLOWED_DATA_NATURES,
    ALLOWED_DEMAND_SIGNAL_TYPES,
    MarketDemandSignal,
)
from app.models.pain_point import ALLOWED_OPPORTUNITY_SIZES
from app.models.product import Product
from app.services.evidence_service import record_evidence
from app.services.trends_service import get_keyword_demand

logger = logging.getLogger(__name__)


def record_competitor_relationship(
    db: Session,
    *,
    owner_user_id: int,
    product_id: int,
    competitor_name: str,
    relationship_type: str,
    evidence_excerpt: str,
    source_url: str | None = None,
    competitor_domain: str | None = None,
    competitor_product_id: int | None = None,
    comparison_summary: str | None = None,
    pricing_comparison_text: str | None = None,
    documented_weaknesses: list[str] | None = None,
    differentiation_notes: str | None = None,
    confidence: float = 0.65,
) -> tuple[CompetitorRelationship, bool]:
    """
    Record an evidence-backed competitor relationship (direct | indirect | substitute |
    open_source | manual_workflow). Requires supporting evidence_excerpt so no entity
    is labeled a competitor without provenance.
    """
    if relationship_type not in ALLOWED_COMPETITOR_RELATIONSHIP_TYPES:
        raise ValueError(f"Invalid relationship_type: {relationship_type}")
    if not (evidence_excerpt or "").strip():
        raise ValueError("Supporting evidence_excerpt is required to record a competitor relationship.")

    ev, _ = record_evidence(
        db,
        owner_user_id=owner_user_id,
        source_name=f"Competitor evidence: {competitor_name}",
        raw_excerpt=evidence_excerpt,
        source_url=source_url,
        source_type="competitor_research",
        product_id=product_id,
        reliability_score=0.7,
        verification_status="INFERRED",
    )

    existing = db.scalar(
        select(CompetitorRelationship).where(
            CompetitorRelationship.owner_user_id == owner_user_id,
            CompetitorRelationship.product_id == product_id,
            CompetitorRelationship.competitor_name == competitor_name.strip(),
            CompetitorRelationship.relationship_type == relationship_type,
        )
    )
    if existing is not None:
        if comparison_summary:
            existing.comparison_summary = comparison_summary
        if pricing_comparison_text:
            existing.pricing_comparison_text = pricing_comparison_text
        if documented_weaknesses:
            existing.documented_weaknesses_json = documented_weaknesses
        if differentiation_notes:
            existing.differentiation_notes = differentiation_notes
        existing.evidence_source_id = ev.id
        db.flush()
        return existing, False

    rel = CompetitorRelationship(
        owner_user_id=owner_user_id,
        product_id=product_id,
        competitor_product_id=competitor_product_id,
        competitor_name=competitor_name.strip()[:255],
        competitor_domain=competitor_domain[:255] if competitor_domain else None,
        relationship_type=relationship_type,
        comparison_summary=comparison_summary,
        pricing_comparison_text=pricing_comparison_text,
        documented_weaknesses_json=documented_weaknesses or [],
        differentiation_notes=differentiation_notes,
        evidence_source_id=ev.id,
        confidence=max(0.0, min(1.0, float(confidence))),
        verification_status="INFERRED",
    )
    db.add(rel)
    db.flush()
    return rel, True


def list_competitor_relationships(
    db: Session,
    *,
    owner_user_id: int,
    page: int = 1,
    limit: int = 20,
    relationship_type: str = "ALL",
    product_id: int | None = None,
) -> dict[str, Any]:
    safe_page = max(1, page)
    safe_limit = max(1, min(100, limit))
    stmt = (
        select(CompetitorRelationship, Product.name)
        .join(Product, Product.id == CompetitorRelationship.product_id)
        .where(CompetitorRelationship.owner_user_id == owner_user_id)
    )
    count_stmt = select(func.count(CompetitorRelationship.id)).where(
        CompetitorRelationship.owner_user_id == owner_user_id
    )

    if relationship_type and relationship_type != "ALL":
        stmt = stmt.where(CompetitorRelationship.relationship_type == relationship_type)
        count_stmt = count_stmt.where(CompetitorRelationship.relationship_type == relationship_type)
    if product_id is not None:
        stmt = stmt.where(CompetitorRelationship.product_id == product_id)
        count_stmt = count_stmt.where(CompetitorRelationship.product_id == product_id)

    total = int(db.scalar(count_stmt) or 0)
    rows = db.execute(
        stmt.order_by(desc(CompetitorRelationship.updated_at))
        .offset((safe_page - 1) * safe_limit)
        .limit(safe_limit)
    ).all()

    return {
        "items": [
            {
                "id": r.id,
                "product_id": r.product_id,
                "product_name": pname,
                "competitor_name": r.competitor_name,
                "competitor_domain": r.competitor_domain,
                "relationship_type": r.relationship_type,
                "comparison_summary": r.comparison_summary,
                "pricing_comparison_text": r.pricing_comparison_text,
                "documented_weaknesses": r.documented_weaknesses_json or [],
                "differentiation_notes": r.differentiation_notes,
                "confidence": r.confidence,
                "verification_status": r.verification_status,
            }
            for r, pname in rows
        ],
        "pagination": {
            "page": safe_page,
            "limit": safe_limit,
            "total": total,
            "total_pages": max(1, (total + safe_limit - 1) // safe_limit),
        },
    }


def record_demand_signal(
    db: Session,
    *,
    owner_user_id: int,
    topic: str,
    signal_type: str,
    data_nature: str,
    source_name: str,
    metric_label: str,
    metric_value_text: str,
    methodology: str,
    limitations: str,
    numeric_value: float | None = None,
    source_url: str | None = None,
    industry: str | None = None,
    opportunity_size: str = "unknown",
    confidence: float = 0.65,
) -> tuple[MarketDemandSignal, bool]:
    """
    Idempotently store a provenance-tracked market demand signal.
    Strictly distinguishes measured, third_party_estimate, search_interest,
    discussion_frequency, ai_inference, and unknown.
    """
    if signal_type not in ALLOWED_DEMAND_SIGNAL_TYPES:
        raise ValueError(f"Invalid signal_type: {signal_type}")
    if data_nature not in ALLOWED_DATA_NATURES:
        raise ValueError(f"Invalid data_nature: {data_nature}")
    if opportunity_size not in ALLOWED_OPPORTUNITY_SIZES:
        opportunity_size = "unknown"

    slug = re.sub(r"[^a-z0-9]+", "-", topic.lower().strip()).strip("-")[:100] or "topic"
    signal_key = f"{slug}:{signal_type}:{source_name.lower()[:60]}"

    ev, _ = record_evidence(
        db,
        owner_user_id=owner_user_id,
        source_name=f"Demand signal ({source_name}): {topic}",
        raw_excerpt=f"{metric_label}: {metric_value_text} | Methodology: {methodology} | Limitations: {limitations}",
        source_url=source_url,
        source_type="market_demand",
        reliability_score=confidence,
        verification_status="VERIFIED FACT" if data_nature == "measured" else "ESTIMATED",
    )

    existing = db.scalar(
        select(MarketDemandSignal).where(
            MarketDemandSignal.owner_user_id == owner_user_id,
            MarketDemandSignal.signal_key == signal_key,
        )
    )
    now = datetime.now(timezone.utc)
    if existing is not None:
        existing.metric_value_text = metric_value_text[:160]
        existing.numeric_value = numeric_value
        existing.collected_at = now
        existing.evidence_source_id = ev.id
        db.flush()
        return existing, False

    sig = MarketDemandSignal(
        owner_user_id=owner_user_id,
        signal_key=signal_key[:255],
        topic=topic.strip()[:255],
        industry=industry,
        opportunity_size=opportunity_size,
        signal_type=signal_type,
        data_nature=data_nature,
        source_name=source_name[:255],
        source_url=source_url[:2048] if source_url else None,
        metric_label=metric_label[:160],
        metric_value_text=metric_value_text[:160],
        numeric_value=numeric_value,
        methodology=methodology,
        limitations=limitations,
        evidence_source_id=ev.id,
        confidence=max(0.0, min(1.0, float(confidence))),
        collected_at=now,
    )
    db.add(sig)
    db.flush()
    return sig, True


def collect_market_demand_signals(
    db: Session,
    *,
    owner_user_id: int,
    topic: str,
    industry: str | None = None,
    opportunity_size: str = "unknown",
) -> dict[str, Any]:
    """
    Gather multi-signal demand evidence for any topic/industry across the full size spectrum
    (tiny solo tools to global businesses) while preserving exact data_nature & limitations.
    """
    q = topic.strip()
    if not q:
        return {"topic": "", "signals_recorded": 0, "errors": ["Empty topic"]}

    recorded = 0
    errors: list[str] = []

    # 1. Google Suggest Autocomplete (explicitly NOT verified search volume)
    try:
        kd = get_keyword_demand(custom_query=q)
        custom = kd.get("custom") or {}
        suggs = custom.get("suggestions") or []
        _, created = record_demand_signal(
            db,
            owner_user_id=owner_user_id,
            topic=q,
            signal_type="autocomplete_suggestion",
            data_nature="search_interest",
            source_name="Google Search Suggest",
            source_url=f"https://www.google.com/search?q={quote_plus(q)}",
            metric_label="Autocomplete Query Breadth",
            metric_value_text=f"{len(suggs)} autocomplete expansions ({custom.get('trend', 'Unknown')})",
            numeric_value=float(len(suggs)),
            methodology="Count of distinct Google Suggest autocomplete expansions returned for the query.",
            limitations="Autocomplete breadth is a search-interest signal ONLY; it is NOT verified monthly search volume or traffic.",
            industry=industry,
            opportunity_size=opportunity_size,
            confidence=0.65,
        )
        if created:
            recorded += 1
    except Exception as exc:
        errors.append(f"Google Suggest error: {exc}")

    # 2. Hacker News Public Discussion Frequency
    try:
        with httpx.Client(timeout=6.0) as client:
            hn = client.get(f"https://hn.algolia.com/api/v1/search?query={quote_plus(q)}&hitsPerPage=1")
            if hn.status_code == 200:
                nb_hits = int(hn.json().get("nbHits") or 0)
                _, created = record_demand_signal(
                    db,
                    owner_user_id=owner_user_id,
                    topic=q,
                    signal_type="public_discussion",
                    data_nature="discussion_frequency",
                    source_name="Hacker News (Algolia)",
                    source_url=f"https://hn.algolia.com/?q={quote_plus(q)}",
                    metric_label="Public HN Mentions",
                    metric_value_text=f"{nb_hits:,} public stories/comments",
                    numeric_value=float(nb_hits),
                    methodology="Total indexed Hacker News stories and comments matching the query.",
                    limitations="Reflects tech-skewed public discussion frequency, NOT unique customer count or total market size.",
                    industry=industry,
                    opportunity_size=opportunity_size,
                    confidence=0.7,
                )
                if created:
                    recorded += 1
    except Exception as exc:
        errors.append(f"HN discussion count error: {exc}")

    # 3. Saved Database Product Presence (Measured internal DB count)
    like = f"%{q}%"
    db_product_count = int(
        db.scalar(
            select(func.count(Product.id)).where(
                Product.owner_user_id == owner_user_id,
                (Product.name.ilike(like))
                | (Product.description.ilike(like))
                | (Product.category.ilike(like)),
            )
        )
        or 0
    )
    _, created = record_demand_signal(
        db,
        owner_user_id=owner_user_id,
        topic=q,
        signal_type="pricing_signal",
        data_nature="measured",
        source_name="Get Idea Saved Product Database",
        metric_label="Matching Enriched Products in DB",
        metric_value_text=f"{db_product_count} matching products",
        numeric_value=float(db_product_count),
        methodology="Direct SQL count of enriched products matching the topic in the founder's database.",
        limitations="Bounded to products enriched in the local database; does not represent global market total.",
        industry=industry,
        opportunity_size=opportunity_size,
        confidence=0.85,
    )
    if created:
        recorded += 1

    db.commit()
    return {"topic": q, "signals_recorded": recorded, "errors": errors}


def list_market_demand_signals(
    db: Session,
    *,
    owner_user_id: int,
    page: int = 1,
    limit: int = 20,
    size_filter: str = "ALL",
    data_nature_filter: str = "ALL",
) -> dict[str, Any]:
    safe_page = max(1, page)
    safe_limit = max(1, min(100, limit))
    stmt = select(MarketDemandSignal).where(MarketDemandSignal.owner_user_id == owner_user_id)
    count_stmt = select(func.count(MarketDemandSignal.id)).where(
        MarketDemandSignal.owner_user_id == owner_user_id
    )

    if size_filter and size_filter != "ALL":
        stmt = stmt.where(MarketDemandSignal.opportunity_size == size_filter)
        count_stmt = count_stmt.where(MarketDemandSignal.opportunity_size == size_filter)
    if data_nature_filter and data_nature_filter != "ALL":
        stmt = stmt.where(MarketDemandSignal.data_nature == data_nature_filter)
        count_stmt = count_stmt.where(MarketDemandSignal.data_nature == data_nature_filter)

    total = int(db.scalar(count_stmt) or 0)
    rows = db.scalars(
        stmt.order_by(desc(MarketDemandSignal.collected_at))
        .offset((safe_page - 1) * safe_limit)
        .limit(safe_limit)
    ).all()

    return {
        "items": [
            {
                "id": s.id,
                "topic": s.topic,
                "industry": s.industry,
                "opportunity_size": s.opportunity_size,
                "signal_type": s.signal_type,
                "data_nature": s.data_nature,
                "source_name": s.source_name,
                "source_url": s.source_url,
                "metric_label": s.metric_label,
                "metric_value_text": s.metric_value_text,
                "methodology": s.methodology,
                "limitations": s.limitations,
                "confidence": s.confidence,
                "collected_at": s.collected_at.isoformat() if s.collected_at else None,
            }
            for s in rows
        ],
        "pagination": {
            "page": safe_page,
            "limit": safe_limit,
            "total": total,
            "total_pages": max(1, (total + safe_limit - 1) // safe_limit),
        },
    }
