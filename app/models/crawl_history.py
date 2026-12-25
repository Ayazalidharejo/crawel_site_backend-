
from datetime import datetime

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class CrawlHistory(Base):
    """
    Records every crawling attempt performed on a website.

    Each crawl receives its own record, allowing us to track
    repeated crawls without creating duplicate website records.
    """

    __tablename__ = "crawl_history"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)

    # Identify which website was crawled.
    website_id: Mapped[int] = mapped_column(
        ForeignKey("websites.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    # Track the current state of the crawling operation.
    status: Mapped[str] = mapped_column(
        String(50),
        default="pending",
        nullable=False,
        index=True,
    )

    # Number of pages discovered during this crawling attempt.
    pages_discovered: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
    )

    # Number of pages successfully processed.
    pages_processed: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
    )

    pages_skipped: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
    )

    pages_failed: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
    )

    robots_status: Mapped[str | None] = mapped_column(
        String(30),
        nullable=True,
    )

    sitemap_status: Mapped[str | None] = mapped_column(
        String(30),
        nullable=True,
    )

    sitemap_locations: Mapped[list[str] | None] = mapped_column(
        JSON,
        nullable=True,
    )

    sitemap_page_urls: Mapped[list[str] | None] = mapped_column(
        JSON,
        nullable=True,
    )

    sitemap_error: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    # Store error details if crawling fails.
    error_message: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    # Record when crawling starts.
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # Record when crawling finishes.
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # Automatically record when the crawl record is created.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
