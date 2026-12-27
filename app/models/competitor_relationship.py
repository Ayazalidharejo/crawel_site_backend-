from sqlalchemy import DateTime, Float, ForeignKey, JSON, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

ALLOWED_COMPETITOR_RELATIONSHIP_TYPES = frozenset(
    {
        "direct",
        "indirect",
        "substitute",
        "open_source",
        "manual_workflow",
    }
)


class CompetitorRelationship(Base):
    """
    Evidence-backed competitor relationship for a Product across all 5 relationship types:
    direct, indirect, substitute, open_source, and manual_workflow.
    """

    __tablename__ = "competitor_relationships"
    __table_args__ = (
        UniqueConstraint(
            "owner_user_id",
            "product_id",
            "competitor_name",
            "relationship_type",
            name="uq_competitor_rel_owner_product_name_type",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    owner_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    competitor_product_id: Mapped[int | None] = mapped_column(
        ForeignKey("products.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    competitor_name: Mapped[str] = mapped_column(String(255), nullable=False)
    competitor_domain: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    relationship_type: Mapped[str] = mapped_column(
        String(32), default="direct", nullable=False, index=True
    )
    comparison_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    feature_comparison_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    pricing_comparison_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    documented_weaknesses_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    differentiation_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence_source_id: Mapped[int | None] = mapped_column(
        ForeignKey("evidence_sources.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    confidence: Mapped[float] = mapped_column(Float, default=0.55, nullable=False)
    verification_status: Mapped[str] = mapped_column(String(32), default="INFERRED", nullable=False)
    created_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
