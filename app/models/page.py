
from datetime import datetime
from typing import Any

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    JSON,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Page(Base):
    """
    Stores individual pages discovered during website crawling.

    Each page belongs to one website. A website cannot have
    duplicate page URLs after URL normalization.

    SEO metadata is also stored so that future analysis can
    use saved information without downloading the page again.
    """

    __tablename__ = "pages"

    # Prevent duplicate URLs within the same website.
    __table_args__ = (
        UniqueConstraint(
            "website_id",
            "url",
            name="uq_page_website_url",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)

    # Connect every page to its parent website.
    website_id: Mapped[int] = mapped_column(
        ForeignKey("websites.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    url: Mapped[str] = mapped_column(
        String(2048),
        nullable=False,
    )

    # Store basic page information extracted during crawling.
    title: Mapped[str | None] = mapped_column(String(500))
    meta_description: Mapped[str | None] = mapped_column(Text)
    content: Mapped[str | None] = mapped_column(Text)

    # Track the page's HTTP response status.
    http_status: Mapped[int | None] = mapped_column(Integer)

    # ========================================================
    # SEO METADATA
    # ========================================================

    # Store the number of H1 headings found on the page.
    h1_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )

    # Store the canonical URL declared by the page.
    canonical_url: Mapped[str | None] = mapped_column(
        String(2048),
        nullable=True,
    )

    # Store robots meta directives such as noindex and nofollow.
    robots_directives: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
    )

    # Store Open Graph metadata used by social sharing platforms.
    og_title: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
    )

    og_description: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    og_image: Mapped[str | None] = mapped_column(
        String(2048),
        nullable=True,
    )

    # Store image statistics for SEO checks.
    image_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )

    images_missing_alt: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )

    # Nullable so older crawls can be identified as having only the
    # combined missing-or-empty count and not a separate empty-alt count.
    images_empty_alt: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    images: Mapped[list[dict[str, Any]] | None] = mapped_column(
        JSON,
        nullable=True,
    )

    external_links: Mapped[list[str] | None] = mapped_column(
        JSON,
        nullable=True,
    )

    twitter_card: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )

    twitter_title: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
    )

    twitter_description: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    twitter_image: Mapped[str | None] = mapped_column(
        String(2048),
        nullable=True,
    )

    structured_data_types: Mapped[list[str] | None] = mapped_column(
        JSON,
        nullable=True,
    )

    structured_data_invalid_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )

    # Store the ordered H1-H6 heading information as JSON.
    heading_structure: Mapped[list[dict[str, Any]] | None] = mapped_column(
        JSON,
        nullable=True,
    )

    # ========================================================
    # CRAWL TIMESTAMPS
    # ========================================================

    # Record when this page was first discovered.
    discovered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    # Record the latest successful crawl of this page.
    last_crawled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
