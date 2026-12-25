
from sqlalchemy import (
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    JSON,
    String,
    Table,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


# Connect websites and technologies through a many-to-many table.
# One website can use multiple technologies, and one technology
# can appear on multiple websites.
website_technologies = Table(
    "website_technologies",
    Base.metadata,
    Column(
        "website_id",
        Integer,
        ForeignKey("websites.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "technology_id",
        Integer,
        ForeignKey("technologies.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("evidence", JSON, nullable=True),
    Column("confidence", Float, nullable=True),
    Column("confidence_level", String(30), nullable=True),
    Column("detection_source", String(80), nullable=True),
    Column(
        "first_detected_at",
        DateTime(timezone=True),
        nullable=True,
        server_default=func.now(),
    ),
    Column(
        "last_detected_at",
        DateTime(timezone=True),
        nullable=True,
        server_default=func.now(),
    ),
)


class Technology(Base):
    """
    Central catalog of technologies detected on websites.

    Examples include React, Next.js, WordPress, PostgreSQL,
    Tailwind CSS and other frameworks, libraries and services.
    """

    __tablename__ = "technologies"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)

    # Technology name must be unique in the central catalog.
    name: Mapped[str] = mapped_column(
        String(255),
        unique=True,
        nullable=False,
        index=True,
    )

    # Categorize the technology, such as framework, CMS or database.
    category: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )

    # Optional vendor or organization behind the technology.
    vendor: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )
