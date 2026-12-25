
from sqlalchemy import (
    DateTime,
    Float,
    ForeignKey,
    JSON,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class WebsiteFeature(Base):
    """
    Stores features and functionality discovered on websites.

    Multiple features can belong to one website.
    Duplicate feature names are prevented within the same website.
    """

    __tablename__ = "website_features"

    __table_args__ = (
        UniqueConstraint(
            "website_id",
            "name",
            name="uq_website_feature_name",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)

    # Connect this feature to its parent website.
    website_id: Mapped[int] = mapped_column(
        ForeignKey("websites.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    # Name of the detected feature.
    name: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )

    # Group features into categories such as authentication or payments.
    category: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )

    # Explain what the feature does and how it appears to work.
    description: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    # Optional reference to the page where the feature was discovered.
    source_page_id: Mapped[int | None] = mapped_column(
        ForeignKey("pages.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    evidence: Mapped[list[str] | None] = mapped_column(
        JSON,
        nullable=True,
    )

    confidence: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    confidence_level: Mapped[str | None] = mapped_column(
        String(30),
        nullable=True,
    )

    detection_source: Mapped[str | None] = mapped_column(
        String(80),
        nullable=True,
    )

    # Record when this feature was first discovered.
    created_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    first_detected_at: Mapped[DateTime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        server_default=func.now(),
    )

    last_detected_at: Mapped[DateTime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        server_default=func.now(),
    )
