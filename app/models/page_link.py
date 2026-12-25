
from datetime import datetime

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class PageLink(Base):
    """
    Store internal links between pages of the same website.

    Each record represents a connection from one source page
    to another destination page.
    """

    __tablename__ = "page_links"

    # Prevent duplicate connections between the same two pages.
    __table_args__ = (
        UniqueConstraint(
            "source_page_id",
            "target_page_id",
            name="uq_page_link_source_target",
        ),
    )

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
        index=True,
    )

    # Page containing the link.
    source_page_id: Mapped[int] = mapped_column(
        ForeignKey("pages.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    # Page opened when the link is followed.
    target_page_id: Mapped[int] = mapped_column(
        ForeignKey("pages.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    # Visible text of the link, when available.
    link_text: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
    )

    # Record when this page connection was first discovered.
    discovered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
