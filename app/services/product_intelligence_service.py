import logging
import re
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import desc, func, insert, select
from sqlalchemy.orm import Session

from app.models.analysis import Analysis
from app.models.company import Company
from app.models.customer_segment import CustomerSegment
from app.models.page import Page
from app.models.pricing_plan import PricingPlan
from app.models.product import Product, product_customer_segments
from app.models.technology import Technology, website_technologies
from app.models.website import Website
from app.models.website_feature import WebsiteFeature
from app.services.auto_discovery_service import (
    _classify_category,
    _detect_real_monetization,
    _root_domain,
)
from app.services.evidence_service import record_claim, record_evidence

logger = logging.getLogger(__name__)

# Matches explicit currency + numeric price observations (e.g. "$19/mo", "€29 / month", "$499/year").
_EXPLICIT_PRICE_RE = re.compile(
    r"(?P<currency>\$|€|£|USD|EUR|GBP)\s*(?P<amount>\d+(?:,\d{3})*(?:\.\d{1,2})?)\s*"
    r"(?:/|\s+per\s+)?(?P<cycle>mo|month|yr|year|annual|seat|user|one-time)?",
    re.I,
)

_CURRENCY_MAP = {"$": "USD", "€": "EUR", "£": "GBP", "usd": "USD", "eur": "EUR", "gbp": "GBP"}
_CYCLE_MAP = {
    "mo": "monthly",
    "month": "monthly",
    "yr": "yearly",
    "year": "yearly",
    "annual": "yearly",
    "seat": "per_seat",
    "user": "per_user",
    "one-time": "one_time",
}


def _normalize_name(raw: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (raw or "").strip().lower()).strip("-") or "unknown"


def _infer_customer_segments(text_blob: str) -> list[dict[str, str]]:
    """Infer high-level customer segments strictly labeled as INFERRED (never VERIFIED FACT)."""
    lower = text_blob.lower()
    segments: list[dict[str, str]] = []
    rules = [
        ("Developers & Engineers", "Developer", "Unknown", ("developer", "api", "sdk", "github", "cli", "devops")),
        ("Enterprise Teams", "B2B", "Enterprise", ("enterprise", "sso", "soc2", "book a demo", "contact sales")),
        ("Small & Medium Businesses", "B2B", "SMB", ("small business", "teams", "startup", "agency", "workflow")),
        ("Consumers & Individuals", "B2C", "Solo", ("personal", "free forever", "for everyone", "individual")),
    ]
    for name, ctype, bsize, keywords in rules:
        if any(kw in lower for kw in keywords):
            segments.append({"name": name, "customer_type": ctype, "business_size": bsize})
    return segments


def _extract_explicit_pricing_observations(
    pages: list[Page],
) -> list[dict[str, Any]]:
    """
    Extract pricing observations ONLY from pages that look like pricing/plans pages
    and contain explicit currency/price strings. Never invents prices or billing cycles.
    """
    observations: list[dict[str, Any]] = []
    seen_prices: set[str] = set()

    for p in pages:
        url_lower = (p.url or "").lower()
        title_lower = (p.title or "").lower()
        is_pricing_page = any(
            tok in url_lower or tok in title_lower
            for tok in ("/pricing", "/plans", "/billing", "pricing", "plans")
        )
        if not is_pricing_page:
            continue

        text = f"{p.title or ''} {p.meta_description or ''} {(p.content or '')[:3000]}"
        lower_text = text.lower()
        has_free_trial = any(t in lower_text for t in ("free trial", "14-day trial", "7-day trial", "try free"))
        has_free_plan = any(t in lower_text for t in ("free plan", "free tier", "free forever", "$0"))

        for match in _EXPLICIT_PRICE_RE.finditer(text):
            raw_price_text = " ".join(match.group(0).split())[:160]
            if raw_price_text in seen_prices:
                continue
            seen_prices.add(raw_price_text)

            raw_amt = match.group("amount").replace(",", "")
            try:
                norm_price: float | None = float(raw_amt)
            except ValueError:
                norm_price = None

            raw_curr = match.group("currency").lower()
            raw_cycle = (match.group("cycle") or "").lower()

            observations.append(
                {
                    "plan_name": f"Observed Plan ({raw_price_text})",
                    "price_text": raw_price_text,
                    "normalized_price": norm_price,
                    "currency": _CURRENCY_MAP.get(raw_curr),
                    "billing_cycle": _CYCLE_MAP.get(raw_cycle) if raw_cycle else None,
                    "is_free_plan": (norm_price == 0.0) if norm_price is not None else has_free_plan,
                    "has_free_trial": has_free_trial,
                    "source_url": p.url,
                }
            )
            if len(observations) >= 6:
                return observations

    return observations


def enrich_single_website(db: Session, website: Website, owner_user_id: int) -> dict[str, int]:
    """
    Idempotently extract Company, Product, PricingPlans, CustomerSegments, EvidenceSources,
    and ResearchClaims from existing saved crawl/analysis data for ONE website.
    Performs ZERO external HTTP requests and ZERO recrawling.
    """
    counts = {
        "companies_created": 0,
        "products_created": 0,
        "pricing_plans_created": 0,
        "segments_created": 0,
        "evidence_created": 0,
        "claims_created": 0,
    }
    now = datetime.now(timezone.utc)

    pages = db.scalars(
        select(Page).where(Page.website_id == website.id).order_by(desc(Page.id)).limit(15)
    ).all()
    latest_analysis = db.scalar(
        select(Analysis)
        .where(Analysis.website_id == website.id)
        .order_by(desc(Analysis.version))
    )
    tech_names = [
        row[0]
        for row in db.execute(
            select(Technology.name)
            .join(website_technologies, Technology.id == website_technologies.c.technology_id)
            .where(website_technologies.c.website_id == website.id)
        ).all()
        if row[0]
    ]
    feature_names = [
        f.feature_name
        for f in db.scalars(
            select(WebsiteFeature).where(WebsiteFeature.website_id == website.id).limit(20)
        ).all()
        if f.feature_name
    ]

    page_urls = [p.url for p in pages]
    combined_text = " ".join(
        filter(
            None,
            [
                website.name or "",
                website.description or "",
                latest_analysis.summary if latest_analysis else "",
                *[p.title or "" for p in pages[:8]],
                *[p.meta_description or "" for p in pages[:8]],
                *[(p.content or "")[:300] for p in pages[:4]],
            ],
        )
    )

    root_dom = _root_domain(website.domain)
    company_key = _normalize_name(root_dom)
    category = _classify_category(website.domain, combined_text) if combined_text else None
    monetization, mon_evidence = (
        _detect_real_monetization(page_urls, combined_text)
        if pages
        else ("Unknown", "No crawled pages available yet")
    )

    # 1. Upsert canonical Company (shared across subdomains/products of same root domain).
    company = db.scalar(
        select(Company).where(
            Company.owner_user_id == owner_user_id,
            Company.canonical_key == company_key,
        )
    )
    if company is None:
        company = Company(
            owner_user_id=owner_user_id,
            canonical_key=company_key,
            name=(website.name or root_dom)[:255],
            normalized_name=_normalize_name(website.name or root_dom),
            primary_domain=root_dom,
            canonical_website_url=f"https://{root_dom}",
            description=website.description,
            industry=category,
            category=category,
            source_provenance=f"crawled_website:{website.domain}",
            confidence=0.7 if pages else 0.4,
            verification_status="VERIFIED FACT" if pages else "UNVERIFIED",
            first_discovered_at=website.created_at or now,
            last_observed_at=now,
        )
        db.add(company)
        db.flush()
        counts["companies_created"] += 1
    else:
        company.last_observed_at = now
        if not company.description and website.description:
            company.description = website.description
        if not company.category and category:
            company.category = category
            company.industry = category

    # 2. Upsert canonical Product (keyed by full domain so 1 Company can own multiple Products).
    product_key = _normalize_name(website.domain)
    product = db.scalar(
        select(Product).where(
            Product.owner_user_id == owner_user_id,
            Product.canonical_key == product_key,
        )
    )
    if product is None:
        product = Product(
            owner_user_id=owner_user_id,
            company_id=company.id,
            primary_website_id=website.id,
            canonical_key=product_key,
            name=(website.name or website.domain)[:255],
            description=website.description or (pages[0].meta_description if pages else None),
            category=category,
            industry=category,
            features_json=feature_names[:20] if feature_names else None,
            monetization_model=monetization if monetization != "Unknown" else None,
            technology_refs_json=tech_names[:20] if tech_names else None,
            source_urls_json=page_urls[:10] if page_urls else [website.url],
            discovery_source="existing_crawl_db",
            confidence=0.7 if pages else 0.35,
            verification_status="INFERRED" if pages else "UNKNOWN",
            first_discovered_at=website.created_at or now,
            last_observed_at=now,
        )
        db.add(product)
        db.flush()
        counts["products_created"] += 1
    else:
        product.company_id = company.id
        product.last_observed_at = now
        if feature_names:
            product.features_json = feature_names[:20]
        if tech_names:
            product.technology_refs_json = tech_names[:20]
        if monetization != "Unknown":
            product.monetization_model = monetization

    # 3. Record raw crawl evidence & monetization claim (preserving raw excerpt safely).
    if pages:
        home_page = pages[0]
        excerpt = " ".join(
            filter(None, [home_page.title, home_page.meta_description, (home_page.content or "")[:600]])
        )
        if excerpt:
            ev, ev_created = record_evidence(
                db,
                owner_user_id=owner_user_id,
                source_name=f"Crawled page: {website.domain}",
                raw_excerpt=excerpt,
                source_url=home_page.url,
                source_type="crawl_page",
                website_id=website.id,
                company_id=company.id,
                product_id=product.id,
                reliability_score=0.75,
                verification_status="VERIFIED FACT",
            )
            if ev_created:
                counts["evidence_created"] += 1

            _, cl_created = record_claim(
                db,
                owner_user_id=owner_user_id,
                claim_key=f"product:{product.id}:monetization",
                claim_text=f"{product.name} monetization appears to be {monetization} ({mon_evidence}).",
                classification="INFERRED",
                confidence=0.65,
                evidence_source_id=ev.id,
                stance="supporting",
                website_id=website.id,
                company_id=company.id,
                product_id=product.id,
            )
            if cl_created:
                counts["claims_created"] += 1

    # 4. Extract explicit pricing plans ONLY when real prices appear on pricing pages.
    pricing_obs = _extract_explicit_pricing_observations(pages)
    if pricing_obs:
        existing_current = db.scalars(
            select(PricingPlan).where(
                PricingPlan.product_id == product.id,
                PricingPlan.is_current.is_(True),
            )
        ).all()
        existing_price_texts = {p.price_text for p in existing_current}
        for obs in pricing_obs:
            if obs["price_text"] in existing_price_texts:
                continue
            plan = PricingPlan(
                product_id=product.id,
                plan_name=obs["plan_name"],
                price_text=obs["price_text"],
                normalized_price=obs["normalized_price"],
                currency=obs["currency"],
                billing_cycle=obs["billing_cycle"],
                is_free_plan=obs["is_free_plan"],
                has_free_trial=obs["has_free_trial"],
                source_url=obs["source_url"],
                is_current=True,
                confidence=0.7,
                verification_status="INFERRED",
                first_observed_at=now,
            )
            db.add(plan)
            db.flush()
            counts["pricing_plans_created"] += 1

    # 5. Extract inferred CustomerSegments (strictly labeled INFERRED).
    for seg_info in _infer_customer_segments(combined_text):
        seg_key = _normalize_name(seg_info["name"])
        seg = db.scalar(
            select(CustomerSegment).where(
                CustomerSegment.owner_user_id == owner_user_id,
                CustomerSegment.canonical_key == seg_key,
            )
        )
        if seg is None:
            seg = CustomerSegment(
                owner_user_id=owner_user_id,
                canonical_key=seg_key,
                name=seg_info["name"],
                industry=category,
                customer_type=seg_info["customer_type"],
                business_size=seg_info["business_size"],
                source_provenance=f"inferred_from_crawl:{website.domain}",
                confidence=0.5,
                verification_status="INFERRED",
            )
            db.add(seg)
            db.flush()
            counts["segments_created"] += 1

        linked = db.execute(
            select(product_customer_segments.c.product_id).where(
                product_customer_segments.c.product_id == product.id,
                product_customer_segments.c.customer_segment_id == seg.id,
            )
        ).first()
        if not linked:
            db.execute(
                insert(product_customer_segments).values(
                    product_id=product.id,
                    customer_segment_id=seg.id,
                )
            )

    return counts


def enrich_websites_batch(
    db: Session,
    *,
    owner_user_id: int,
    offset: int = 0,
    limit: int = 25,
) -> dict[str, Any]:
    """
    Controlled, bounded batch enrichment over existing saved websites.
    Hard-capped at limit <= 100 per call so 2,440+ websites never run in one unbounded operation.
    """
    safe_offset = max(0, offset)
    safe_limit = max(1, min(100, limit))

    total_websites = int(
        db.scalar(
            select(func.count(Website.id)).where(Website.owner_user_id == owner_user_id)
        )
        or 0
    )
    batch = db.scalars(
        select(Website)
        .where(Website.owner_user_id == owner_user_id)
        .order_by(Website.id.asc())
        .offset(safe_offset)
        .limit(safe_limit)
    ).all()

    totals = {
        "companies_created": 0,
        "products_created": 0,
        "pricing_plans_created": 0,
        "segments_created": 0,
        "evidence_created": 0,
        "claims_created": 0,
    }
    processed = 0
    errors = 0

    for w in batch:
        try:
            c = enrich_single_website(db, w, owner_user_id)
            for k in totals:
                totals[k] += c[k]
            processed += 1
        except Exception as exc:
            logger.warning("Product intelligence enrichment failed for %s: %s", w.domain, exc)
            errors += 1

    db.commit()
    next_offset = safe_offset + processed
    return {
        "processed_in_batch": processed,
        "errors_in_batch": errors,
        "offset": safe_offset,
        "limit": safe_limit,
        "next_offset": next_offset if next_offset < total_websites else None,
        "total_websites": total_websites,
        "has_more": next_offset < total_websites,
        **totals,
    }
