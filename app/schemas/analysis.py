
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class AnalysisResponse(BaseModel):
    """
    Define the complete response returned after website analysis.

    This schema validates the saved analysis record before
    returning it to the API client.
    """

    model_config = ConfigDict(from_attributes=True)

    success: bool
    analysis_id: int
    website_id: int
    version: int
    status: str
    summary: str | None
    findings: dict[str, Any] | None
    created_at: datetime
    completed_at: datetime | None

class AnalysisHistoryItem(BaseModel):
    """Represent one entry in the analysis history."""

    analysis_id: int
    version: int
    status: str
    summary: str | None
    crawl_history_id: int | None
    created_at: datetime
    completed_at: datetime | None


class AnalysisHistoryResponse(BaseModel):
    """Represent a paginated analysis history response."""

    success: bool
    website_id: int
    total: int
    page: int
    limit: int
    analyses: list[AnalysisHistoryItem]
