from pydantic import BaseModel, Field


class CompetitorCreate(BaseModel):
    """Validate a competitor URL and optional public metadata."""

    url: str = Field(
        min_length=4,
        max_length=2048,
        examples=["https://competitor.example"],
    )
    name: str | None = Field(default=None, max_length=255)
    description: str | None = None
