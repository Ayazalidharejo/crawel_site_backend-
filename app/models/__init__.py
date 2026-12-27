
"""
Central model imports for SQLAlchemy and Alembic.

Importing every model here registers its table with Base.metadata,
allowing Alembic to detect all database schema changes.
"""

from app.models.user import User
from app.models.website import Website
from app.models.page import Page
from app.models.technology import Technology, website_technologies
from app.models.website_feature import WebsiteFeature
from app.models.crawl_history import CrawlHistory
from app.models.analysis import Analysis
# Register the page-to-page link graph model.
from app.models.page_link import PageLink
from app.models.website_competitor import WebsiteCompetitor
from app.models.analysis_job import AnalysisJob
from app.models.auth_attempt import AuthAttempt
from app.models.company import Company
from app.models.customer_segment import CustomerSegment
from app.models.product import Product, product_customer_segments
from app.models.pricing_plan import PricingPlan
from app.models.evidence_source import EvidenceSource
from app.models.research_claim import ResearchClaim, claim_evidence_links
from app.models.pain_point import PainPoint
from app.models.customer_feedback import CustomerFeedback
from app.models.competitor_relationship import CompetitorRelationship
from app.models.market_demand_signal import MarketDemandSignal
from app.models.opportunity import Opportunity
from app.models.opportunity_evaluation import OpportunityEvaluation
from app.models.opportunity_score import OpportunityScore
from app.models.validation_experiment import ValidationExperiment
from app.models.validation_result import ValidationResult
from app.models.business_blueprint import BusinessBlueprint
from app.models.blueprint_milestone import BlueprintMilestone
from app.models.blueprint_version import BlueprintVersion


__all__ = [
    "User",
    "Website",
    "Page",
    "Technology",
    "website_technologies",
    "WebsiteFeature",
    "CrawlHistory",
    "Analysis",
    "WebsiteCompetitor",
    "AnalysisJob",
    "AuthAttempt",
    "Company",
    "CustomerSegment",
    "Product",
    "product_customer_segments",
    "PricingPlan",
    "EvidenceSource",
    "ResearchClaim",
    "claim_evidence_links",
    "PainPoint",
    "CustomerFeedback",
    "CompetitorRelationship",
    "MarketDemandSignal",
    "Opportunity",
    "OpportunityEvaluation",
    "OpportunityScore",
    "ValidationExperiment",
    "ValidationResult",
    "BusinessBlueprint",
    "BlueprintMilestone",
    "BlueprintVersion",
]
