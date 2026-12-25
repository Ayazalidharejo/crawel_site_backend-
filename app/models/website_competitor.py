from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class WebsiteCompetitor(Base):
    """Associate one tracked website with a separately stored competitor."""

    __tablename__ = "website_competitors"
    __table_args__ = (
        UniqueConstraint(
            "primary_website_id",
            "competitor_website_id",
            name="uq_website_competitor_pair",
        ),
        Index("ix_website_competitor_primary", "primary_website_id"),
        Index("ix_website_competitor_competitor", "competitor_website_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)

    primary_website_id: Mapped[int] = mapped_column(
        ForeignKey("websites.id", ondelete="CASCADE"),
        nullable=False,
    )

    competitor_website_id: Mapped[int] = mapped_column(
        ForeignKey("websites.id", ondelete="CASCADE"),
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
