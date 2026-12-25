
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
]
