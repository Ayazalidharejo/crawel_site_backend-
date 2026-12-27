import hashlib
import re
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import desc, func, insert, select
from sqlalchemy.orm import Session

from app.models.evidence_source import EvidenceSource
from app.models.research_claim import (
    ALLOWED_CLAIM_CLASSIFICATIONS,
    ResearchClaim,
    claim_evidence_links,
)

# Prompt-injection & untrusted instruction patterns commonly embedded in scraped webpages.
_UNTRUSTED_INSTRUCTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions?", re.I),
    re.compile(r"disregard\s+(all\s+)?(previous|prior|system)\s+(rules?|instructions?)", re.I),
    re.compile(r"override\s+(system|developer|safety)\s+(prompt|instructions?|policy)", re.I),
    re.compile(r"you\s+are\s+now\s+(a|an|the)\s+", re.I),
    re.compile(r"(reveal|print|dump|output)\s+(your\s+)?(system\s+prompt|api\s*key|secret)", re.I),
    re.compile(r"(execute|run)\s+(shell|bash|powershell|sql|command)", re.I),
    re.compile(r"<\s*script\b[^>]*>.*?<\s*/\s*script\s*>", re.I | re.S),
]


def sanitize_untrusted_text(raw_text: str) -> tuple[str, bool]:
    """
    Sanitize external webpage text for safe downstream AI consumption WITHOUT
    modifying or destroying the original raw_excerpt stored in EvidenceSource.

    Returns (sanitized_text, contains_untrusted_instructions).
    """
    if not raw_text:
        return "", False

    contains_untrusted = False
    cleaned = raw_text
    for pattern in _UNTRUSTED_INSTRUCTION_PATTERNS:
        if pattern.search(cleaned):
            contains_untrusted = True
            cleaned = pattern.sub("[UNTRUSTED_INSTRUCTION_REDACTED]", cleaned)

    # Normalize excessive whitespace for clean display/storage.
    cleaned = " ".join(cleaned.split())
    return cleaned[:4000], contains_untrusted


def _compute_content_hash(source_url: str | None, raw_excerpt: str) -> str:
    payload = f"{(source_url or '').strip().lower()}||{raw_excerpt.strip()}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def record_evidence(
    db: Session,
    *,
    owner_user_id: int | None,
    source_name: str,
    raw_excerpt: str,
    source_url: str | None = None,
    source_type: str = "webpage",
    publication_date: datetime | None = None,
    website_id: int | None = None,
    company_id: int | None = None,
    product_id: int | None = None,
    reliability_score: float = 0.65,
    verification_status: str = "UNVERIFIED",
) -> tuple[EvidenceSource, bool]:
    """
    Centralized, idempotent evidence creation.
    Preserves raw_excerpt untouched alongside sanitized_excerpt and flags prompt-injection attempts.
    Returns (EvidenceSource, created_new).
    """
    if verification_status not in ALLOWED_CLAIM_CLASSIFICATIONS:
        verification_status = "UNVERIFIED"

    raw_clean = (raw_excerpt or "").strip()[:8000]
    sanitized, contains_untrusted = sanitize_untrusted_text(raw_clean)
    content_hash = _compute_content_hash(source_url, raw_clean)

    existing = db.scalar(
        select(EvidenceSource).where(
            EvidenceSource.owner_user_id == owner_user_id,
            EvidenceSource.content_hash == content_hash,
        )
    )
    if existing is not None:
        # Update entity links if newly discovered without overwriting raw_excerpt.
        if website_id and existing.website_id is None:
            existing.website_id = website_id
        if company_id and existing.company_id is None:
            existing.company_id = company_id
        if product_id and existing.product_id is None:
            existing.product_id = product_id
        db.flush()
        return existing, False

    ev = EvidenceSource(
        owner_user_id=owner_user_id,
        content_hash=content_hash,
        source_url=source_url[:2048] if source_url else None,
        source_type=source_type[:64],
        source_name=source_name[:255],
        raw_excerpt=raw_clean,
        sanitized_excerpt=sanitized,
        contains_untrusted_instructions=contains_untrusted,
        publication_date=publication_date,
        collected_at=datetime.now(timezone.utc),
        website_id=website_id,
        company_id=company_id,
        product_id=product_id,
        reliability_score=max(0.0, min(1.0, float(reliability_score))),
        verification_status=verification_status,
    )
    db.add(ev)
    db.flush()
    return ev, True


def record_claim(
    db: Session,
    *,
    owner_user_id: int | None,
    claim_key: str,
    claim_text: str,
    classification: str = "INFERRED",
    confidence: float = 0.5,
    evidence_source_id: int | None = None,
    stance: str = "supporting",
    website_id: int | None = None,
    company_id: int | None = None,
    product_id: int | None = None,
) -> tuple[ResearchClaim, bool]:
    """
    Create or update a ResearchClaim and link it to supporting or contradicting EvidenceSources.
    If both supporting and contradicting evidence exist for the same claim_key, classification
    is automatically upgraded to 'CONTRADICTED' to preserve source disagreement.
    """
    if classification not in ALLOWED_CLAIM_CLASSIFICATIONS:
        raise ValueError(f"Invalid claim classification: {classification}")
    if stance not in ("supporting", "contradicting", "neutral"):
        stance = "supporting"

    existing = db.scalar(
        select(ResearchClaim).where(
            ResearchClaim.owner_user_id == owner_user_id,
            ResearchClaim.claim_key == claim_key,
        )
    )
    now = datetime.now(timezone.utc)
    created = False

    if existing is None:
        existing = ResearchClaim(
            owner_user_id=owner_user_id,
            claim_key=claim_key[:255],
            claim_text=claim_text.strip(),
            classification=classification,
            confidence=max(0.0, min(1.0, float(confidence))),
            supporting_summary=claim_text.strip() if stance == "supporting" else None,
            contradicting_summary=claim_text.strip() if stance == "contradicting" else None,
            website_id=website_id,
            company_id=company_id,
            product_id=product_id,
            first_recorded_at=now,
            last_verified_at=now if classification == "VERIFIED FACT" else None,
        )
        db.add(existing)
        db.flush()
        created = True
    else:
        if stance == "contradicting":
            existing.contradicting_summary = claim_text.strip()
        elif stance == "supporting" and not existing.supporting_summary:
            existing.supporting_summary = claim_text.strip()
        if classification == "VERIFIED FACT" and existing.classification != "CONTRADICTED":
            existing.last_verified_at = now

    if evidence_source_id is not None:
        already_linked = db.execute(
            select(claim_evidence_links.c.claim_id).where(
                claim_evidence_links.c.claim_id == existing.id,
                claim_evidence_links.c.evidence_source_id == evidence_source_id,
            )
        ).first()
        if not already_linked:
            db.execute(
                insert(claim_evidence_links).values(
                    claim_id=existing.id,
                    evidence_source_id=evidence_source_id,
                    stance=stance,
                )
            )
            db.flush()

    # Preserve disagreement: if both supporting and contradicting links exist -> CONTRADICTED.
    stances = {
        row[0]
        for row in db.execute(
            select(claim_evidence_links.c.stance).where(
                claim_evidence_links.c.claim_id == existing.id
            )
        ).all()
    }
    if "supporting" in stances and "contradicting" in stances:
        existing.classification = "CONTRADICTED"
    elif existing.supporting_summary and existing.contradicting_summary:
        existing.classification = "CONTRADICTED"

    db.flush()
    return existing, created


def list_evidence_sources(
    db: Session,
    *,
    owner_user_id: int,
    page: int = 1,
    limit: int = 20,
    product_id: int | None = None,
) -> dict[str, Any]:
    safe_page = max(1, page)
    safe_limit = max(1, min(100, limit))
    stmt = select(EvidenceSource).where(EvidenceSource.owner_user_id == owner_user_id)
    count_stmt = select(func.count(EvidenceSource.id)).where(
        EvidenceSource.owner_user_id == owner_user_id
    )
    if product_id is not None:
        stmt = stmt.where(EvidenceSource.product_id == product_id)
        count_stmt = count_stmt.where(EvidenceSource.product_id == product_id)

    total = int(db.scalar(count_stmt) or 0)
    rows = db.scalars(
        stmt.order_by(desc(EvidenceSource.collected_at))
        .offset((safe_page - 1) * safe_limit)
        .limit(safe_limit)
    ).all()

    return {
        "items": [
            {
                "id": r.id,
                "source_url": r.source_url,
                "source_type": r.source_type,
                "source_name": r.source_name,
                "raw_excerpt": r.raw_excerpt,
                "sanitized_excerpt": r.sanitized_excerpt,
                "contains_untrusted_instructions": r.contains_untrusted_instructions,
                "collected_at": r.collected_at.isoformat() if r.collected_at else None,
                "website_id": r.website_id,
                "company_id": r.company_id,
                "product_id": r.product_id,
                "reliability_score": r.reliability_score,
                "verification_status": r.verification_status,
            }
            for r in rows
        ],
        "pagination": {
            "page": safe_page,
            "limit": safe_limit,
            "total": total,
            "total_pages": max(1, (total + safe_limit - 1) // safe_limit),
        },
    }


def list_research_claims(
    db: Session,
    *,
    owner_user_id: int,
    page: int = 1,
    limit: int = 20,
    classification: str | None = None,
    product_id: int | None = None,
) -> dict[str, Any]:
    safe_page = max(1, page)
    safe_limit = max(1, min(100, limit))
    stmt = select(ResearchClaim).where(ResearchClaim.owner_user_id == owner_user_id)
    count_stmt = select(func.count(ResearchClaim.id)).where(
        ResearchClaim.owner_user_id == owner_user_id
    )
    if classification and classification in ALLOWED_CLAIM_CLASSIFICATIONS:
        stmt = stmt.where(ResearchClaim.classification == classification)
        count_stmt = count_stmt.where(ResearchClaim.classification == classification)
    if product_id is not None:
        stmt = stmt.where(ResearchClaim.product_id == product_id)
        count_stmt = count_stmt.where(ResearchClaim.product_id == product_id)

    total = int(db.scalar(count_stmt) or 0)
    rows = db.scalars(
        stmt.order_by(desc(ResearchClaim.updated_at))
        .offset((safe_page - 1) * safe_limit)
        .limit(safe_limit)
    ).all()

    return {
        "items": [
            {
                "id": r.id,
                "claim_key": r.claim_key,
                "claim_text": r.claim_text,
                "classification": r.classification,
                "confidence": r.confidence,
                "supporting_summary": r.supporting_summary,
                "contradicting_summary": r.contradicting_summary,
                "website_id": r.website_id,
                "company_id": r.company_id,
                "product_id": r.product_id,
                "first_recorded_at": r.first_recorded_at.isoformat() if r.first_recorded_at else None,
                "last_verified_at": r.last_verified_at.isoformat() if r.last_verified_at else None,
            }
            for r in rows
        ],
        "pagination": {
            "page": safe_page,
            "limit": safe_limit,
            "total": total,
            "total_pages": max(1, (total + safe_limit - 1) // safe_limit),
        },
    }
