
from datetime import datetime

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Analysis(Base):
    """
    Stores website analysis results and historical versions.

    Every analysis is a separate record, preserving previous
    results when the same website is analyzed again.
    """

    __tablename__ = "analyses"
    __table_args__ = (
        UniqueConstraint(
            "website_id",
            "version",
            name="uq_analysis_website_version",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)

    # Identify the website associated with this analysis.
    website_id: Mapped[int] = mapped_column(
        ForeignKey("websites.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    # Optionally connect the analysis to a specific crawl operation.
    crawl_history_id: Mapped[int | None] = mapped_column(
        ForeignKey("crawl_history.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    # Keep track of analysis versions for the same website.
    version: Mapped[int] = mapped_column(
        Integer,
        default=1,
        nullable=False,
    )

    # Track whether analysis is pending, processing, completed or failed.
    status: Mapped[str] = mapped_column(
        String(50),
        default="pending",
        nullable=False,
        index=True,
    )

    # Store a readable summary of the research.
    summary: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    # Store structured findings, including discovered structure,
    # functionality, design observations and generated ideas.
    findings: Mapped[dict | None] = mapped_column(
        JSON,
        nullable=True,
    )

    # Automatically record when the analysis is created.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    # Record when the analysis is completed.
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
