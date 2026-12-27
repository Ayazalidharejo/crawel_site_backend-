from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user, require_csrf
from app.db.session import get_db
from app.models.business_blueprint import BusinessBlueprint
from app.models.company import Company
from app.models.competitor_relationship import CompetitorRelationship
from app.models.customer_segment import CustomerSegment
from app.models.evidence_source import EvidenceSource
from app.models.market_demand_signal import MarketDemandSignal
from app.models.opportunity import Opportunity
from app.models.page import Page
from app.models.pain_point import PainPoint
from app.models.pricing_plan import PricingPlan
from app.models.product import Product
from app.models.research_claim import ResearchClaim
from app.models.user import User
from app.models.validation_experiment import ValidationExperiment
from app.models.website import Website
from app.services.evidence_service import list_evidence_sources, list_research_claims
from app.services.market_research_service import (
    collect_market_demand_signals,
    list_competitor_relationships,
    list_market_demand_signals,
    record_competitor_relationship,
)
from app.services.pain_point_service import discover_public_pain_points, list_pain_points
from app.services.product_intelligence_service import enrich_websites_batch

router = APIRouter(prefix="/intelligence", tags=["product-intelligence"])


class EnrichBatchRequest(BaseModel):
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=25, ge=1, le=100)


@router.get("/command-center")
def get_command_center_metrics(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Real database-only metrics for the Research Command Center (zero fabricated numbers)."""
    uid = current_user.id
    return {
        "websites": int(db.scalar(select(func.count(Website.id)).where(Website.owner_user_id == uid)) or 0),
        "crawled_pages": int(
            db.scalar(
                select(func.count(Page.id))
                .join(Website, Website.id == Page.website_id)
                .where(Website.owner_user_id == uid)
            )
            or 0
        ),
        "companies": int(db.scalar(select(func.count(Company.id)).where(Company.owner_user_id == uid)) or 0),
        "products": int(db.scalar(select(func.count(Product.id)).where(Product.owner_user_id == uid)) or 0),
        "pricing_plans": int(
            db.scalar(
                select(func.count(PricingPlan.id))
                .join(Product, Product.id == PricingPlan.product_id)
                .where(Product.owner_user_id == uid)
            )
            or 0
        ),
        "pain_points": int(db.scalar(select(func.count(PainPoint.id)).where(PainPoint.owner_user_id == uid)) or 0),
        "competitor_relationships": int(
            db.scalar(select(func.count(CompetitorRelationship.id)).where(CompetitorRelationship.owner_user_id == uid))
            or 0
        ),
        "demand_signals": int(
            db.scalar(select(func.count(MarketDemandSignal.id)).where(MarketDemandSignal.owner_user_id == uid)) or 0
        ),
        "opportunities_total": int(
            db.scalar(select(func.count(Opportunity.id)).where(Opportunity.owner_user_id == uid)) or 0
        ),
        "opportunities_validating": int(
            db.scalar(
                select(func.count(Opportunity.id)).where(
                    Opportunity.owner_user_id == uid,
                    Opportunity.status.in_(["validating", "needs_more_evidence", "partially_validated"]),
                )
            )
            or 0
        ),
        "opportunities_validated": int(
            db.scalar(
                select(func.count(Opportunity.id)).where(
                    Opportunity.owner_user_id == uid,
                    Opportunity.status == "validated",
                )
            )
            or 0
        ),
        "active_experiments": int(
            db.scalar(
                select(func.count(ValidationExperiment.id)).where(
                    ValidationExperiment.owner_user_id == uid,
                    ValidationExperiment.status.in_(["planned", "running"]),
                )
            )
            or 0
        ),
        "generated_blueprints": int(
            db.scalar(select(func.count(BusinessBlueprint.id)).where(BusinessBlueprint.owner_user_id == uid)) or 0
        ),
        "evidence_sources": int(
            db.scalar(select(func.count(EvidenceSource.id)).where(EvidenceSource.owner_user_id == uid)) or 0
        ),
        "research_claims": int(
            db.scalar(select(func.count(ResearchClaim.id)).where(ResearchClaim.owner_user_id == uid)) or 0
        ),
    }


@router.get("/summary")
def get_intelligence_summary(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    uid = current_user.id
    return {
        "companies": int(
            db.scalar(select(func.count(Company.id)).where(Company.owner_user_id == uid)) or 0
        ),
        "products": int(
            db.scalar(select(func.count(Product.id)).where(Product.owner_user_id == uid)) or 0
        ),
        "pricing_plans": int(
            db.scalar(
                select(func.count(PricingPlan.id))
                .join(Product, Product.id == PricingPlan.product_id)
                .where(Product.owner_user_id == uid)
            )
            or 0
        ),
        "customer_segments": int(
            db.scalar(
                select(func.count(CustomerSegment.id)).where(CustomerSegment.owner_user_id == uid)
            )
            or 0
        ),
        "evidence_sources": int(
            db.scalar(
                select(func.count(EvidenceSource.id)).where(EvidenceSource.owner_user_id == uid)
            )
            or 0
        ),
        "research_claims": int(
            db.scalar(
                select(func.count(ResearchClaim.id)).where(ResearchClaim.owner_user_id == uid)
            )
            or 0
        ),
        "pain_points": int(
            db.scalar(select(func.count(PainPoint.id)).where(PainPoint.owner_user_id == uid)) or 0
        ),
        "competitor_relationships": int(
            db.scalar(
                select(func.count(CompetitorRelationship.id)).where(
                    CompetitorRelationship.owner_user_id == uid
                )
            )
            or 0
        ),
        "demand_signals": int(
            db.scalar(
                select(func.count(MarketDemandSignal.id)).where(
                    MarketDemandSignal.owner_user_id == uid
                )
            )
            or 0
        ),
    }


@router.post("/enrich-batch", dependencies=[Depends(require_csrf)])
def run_enrichment_batch(
    payload: EnrichBatchRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Run controlled, bounded enrichment over existing saved websites (max 100 per call, zero recrawling)."""
    return enrich_websites_batch(
        db,
        owner_user_id=current_user.id,
        offset=payload.offset,
        limit=payload.limit,
    )


@router.get("/companies")
def list_companies(
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    search: str = Query(""),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    stmt = select(Company).where(Company.owner_user_id == current_user.id)
    count_stmt = select(func.count(Company.id)).where(Company.owner_user_id == current_user.id)
    q = search.strip()
    if q:
        like = f"%{q}%"
        stmt = stmt.where((Company.name.ilike(like)) | (Company.primary_domain.ilike(like)))
        count_stmt = count_stmt.where(
            (Company.name.ilike(like)) | (Company.primary_domain.ilike(like))
        )

    total = int(db.scalar(count_stmt) or 0)
    rows = db.scalars(
        stmt.order_by(desc(Company.last_observed_at))
        .offset((page - 1) * limit)
        .limit(limit)
    ).all()

    return {
        "items": [
            {
                "id": c.id,
                "name": c.name,
                "primary_domain": c.primary_domain,
                "canonical_website_url": c.canonical_website_url,
                "industry": c.industry,
                "category": c.category,
                "confidence": c.confidence,
                "verification_status": c.verification_status,
                "source_provenance": c.source_provenance,
                "last_observed_at": c.last_observed_at.isoformat() if c.last_observed_at else None,
            }
            for c in rows
        ],
        "pagination": {
            "page": page,
            "limit": limit,
            "total": total,
            "total_pages": max(1, (total + limit - 1) // limit),
        },
    }


@router.get("/products")
def list_products(
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    search: str = Query(""),
    category: str = Query("ALL"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    stmt = select(Product).where(Product.owner_user_id == current_user.id)
    count_stmt = select(func.count(Product.id)).where(Product.owner_user_id == current_user.id)
    q = search.strip()
    if q:
        like = f"%{q}%"
        stmt = stmt.where((Product.name.ilike(like)) | (Product.description.ilike(like)))
        count_stmt = count_stmt.where(
            (Product.name.ilike(like)) | (Product.description.ilike(like))
        )
    if category and category != "ALL":
        stmt = stmt.where(Product.category == category)
        count_stmt = count_stmt.where(Product.category == category)

    total = int(db.scalar(count_stmt) or 0)
    rows = db.scalars(
        stmt.order_by(desc(Product.last_observed_at))
        .offset((page - 1) * limit)
        .limit(limit)
    ).all()

    return {
        "items": [
            {
                "id": p.id,
                "company_id": p.company_id,
                "primary_website_id": p.primary_website_id,
                "name": p.name,
                "description": p.description,
                "category": p.category,
                "industry": p.industry,
                "monetization_model": p.monetization_model,
                "features": p.features_json or [],
                "technologies": p.technology_refs_json or [],
                "confidence": p.confidence,
                "verification_status": p.verification_status,
                "last_observed_at": p.last_observed_at.isoformat() if p.last_observed_at else None,
            }
            for p in rows
        ],
        "pagination": {
            "page": page,
            "limit": limit,
            "total": total,
            "total_pages": max(1, (total + limit - 1) // limit),
        },
    }


@router.get("/pricing-plans")
def list_pricing_plans(
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    product_id: int | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    stmt = (
        select(PricingPlan, Product.name)
        .join(Product, Product.id == PricingPlan.product_id)
        .where(Product.owner_user_id == current_user.id)
    )
    count_stmt = (
        select(func.count(PricingPlan.id))
        .join(Product, Product.id == PricingPlan.product_id)
        .where(Product.owner_user_id == current_user.id)
    )
    if product_id is not None:
        stmt = stmt.where(PricingPlan.product_id == product_id)
        count_stmt = count_stmt.where(PricingPlan.product_id == product_id)

    total = int(db.scalar(count_stmt) or 0)
    rows = db.execute(
        stmt.order_by(desc(PricingPlan.first_observed_at))
        .offset((page - 1) * limit)
        .limit(limit)
    ).all()

    return {
        "items": [
            {
                "id": plan.id,
                "product_id": plan.product_id,
                "product_name": pname,
                "plan_name": plan.plan_name,
                "price_text": plan.price_text,
                "normalized_price": plan.normalized_price,
                "currency": plan.currency,
                "billing_cycle": plan.billing_cycle,
                "is_free_plan": plan.is_free_plan,
                "has_free_trial": plan.has_free_trial,
                "source_url": plan.source_url,
                "is_current": plan.is_current,
                "confidence": plan.confidence,
                "verification_status": plan.verification_status,
            }
            for plan, pname in rows
        ],
        "pagination": {
            "page": page,
            "limit": limit,
            "total": total,
            "total_pages": max(1, (total + limit - 1) // limit),
        },
    }


@router.get("/evidence")
def get_evidence_sources(
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    product_id: int | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return list_evidence_sources(
        db, owner_user_id=current_user.id, page=page, limit=limit, product_id=product_id
    )


@router.get("/claims")
def get_research_claims(
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    classification: str | None = Query(default=None),
    product_id: int | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return list_research_claims(
        db,
        owner_user_id=current_user.id,
        page=page,
        limit=limit,
        classification=classification,
        product_id=product_id,
    )


class PainPointDiscoverRequest(BaseModel):
    topic: str = Field(..., min_length=2, max_length=160)
    industry: str | None = Field(default=None, max_length=120)
    opportunity_size_hint: str = Field(default="unknown", max_length=64)
    max_per_source: int = Field(default=8, ge=1, le=15)


class CompetitorRelationshipCreate(BaseModel):
    product_id: int
    competitor_name: str = Field(..., min_length=1, max_length=255)
    relationship_type: str = Field(default="direct")
    evidence_excerpt: str = Field(..., min_length=5, max_length=2000)
    source_url: str | None = None
    competitor_domain: str | None = None
    comparison_summary: str | None = None
    pricing_comparison_text: str | None = None
    documented_weaknesses: list[str] = Field(default_factory=list)
    differentiation_notes: str | None = None


class MarketDemandCollectRequest(BaseModel):
    topic: str = Field(..., min_length=2, max_length=160)
    industry: str | None = Field(default=None, max_length=120)
    opportunity_size: str = Field(default="unknown", max_length=64)


@router.post("/pain-points/discover", dependencies=[Depends(require_csrf)])
def discover_pain_points_endpoint(
    payload: PainPointDiscoverRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return discover_public_pain_points(
        db,
        owner_user_id=current_user.id,
        topic=payload.topic,
        industry=payload.industry,
        opportunity_size_hint=payload.opportunity_size_hint,
        max_per_source=payload.max_per_source,
    )


@router.get("/pain-points")
def get_pain_points_endpoint(
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    size: str = Query("ALL"),
    category: str = Query("ALL"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return list_pain_points(
        db,
        owner_user_id=current_user.id,
        page=page,
        limit=limit,
        size_filter=size,
        category_filter=category,
    )


@router.post("/competitors", dependencies=[Depends(require_csrf)])
def create_competitor_relationship_endpoint(
    payload: CompetitorRelationshipCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        rel, created = record_competitor_relationship(
            db,
            owner_user_id=current_user.id,
            product_id=payload.product_id,
            competitor_name=payload.competitor_name,
            relationship_type=payload.relationship_type,
            evidence_excerpt=payload.evidence_excerpt,
            source_url=payload.source_url,
            competitor_domain=payload.competitor_domain,
            comparison_summary=payload.comparison_summary,
            pricing_comparison_text=payload.pricing_comparison_text,
            documented_weaknesses=payload.documented_weaknesses,
            differentiation_notes=payload.differentiation_notes,
        )
        db.commit()
        return {"id": rel.id, "created": created, "relationship_type": rel.relationship_type}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/competitors")
def get_competitor_relationships_endpoint(
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    relationship_type: str = Query("ALL"),
    product_id: int | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return list_competitor_relationships(
        db,
        owner_user_id=current_user.id,
        page=page,
        limit=limit,
        relationship_type=relationship_type,
        product_id=product_id,
    )


@router.post("/demand/collect", dependencies=[Depends(require_csrf)])
def collect_market_demand_endpoint(
    payload: MarketDemandCollectRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return collect_market_demand_signals(
        db,
        owner_user_id=current_user.id,
        topic=payload.topic,
        industry=payload.industry,
        opportunity_size=payload.opportunity_size,
    )


@router.get("/demand")
def get_market_demand_signals_endpoint(
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    size: str = Query("ALL"),
    data_nature: str = Query("ALL"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return list_market_demand_signals(
        db,
        owner_user_id=current_user.id,
        page=page,
        limit=limit,
        size_filter=size,
        data_nature_filter=data_nature,
    )
