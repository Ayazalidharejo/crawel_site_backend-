from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


WebsiteStatus = Literal[
    "discovered",
    "crawling",
    "crawled",
    "analyzed",
    "inactive",
]


class WebsiteCreate(BaseModel):
    """
    Validate data received when a user submits a website.
    """

    # Accept the website URL and enforce a reasonable length limit.
    url: str = Field(
        min_length=4,
        max_length=2048,
        examples=["https://example.com"],
    )


class WebsiteResponse(BaseModel):
    """
    Define the website data returned by the API.
    """

    # Allow Pydantic to read values directly from SQLAlchemy models.
    model_config = ConfigDict(from_attributes=True)

    id: int
    domain: str
    url: str
    name: str | None
    description: str | None
    status: str
    last_analyzed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class WebsiteUpdate(BaseModel):
    """Validate partial updates to a registered website."""

    url: str | None = Field(default=None, min_length=4, max_length=2048)
    name: str | None = Field(default=None, max_length=255)
    description: str | None = None
    status: WebsiteStatus | None = None