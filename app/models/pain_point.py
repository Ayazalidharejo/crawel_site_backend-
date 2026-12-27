from sqlalchemy import DateTime, Float, ForeignKey, Integer, JSON, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

ALLOWED_PAIN_CATEGORIES = frozenset(
    {
        "complaint",
        "missing_feature",
        "expensive",
        "difficult_workflow",
        "poor_integration",
        "manual_task",
        "underserved_segment",
        "alternative_request",
    }
)

ALLOWED_OPPORTUNITY_SIZES = frozenset(
    {
        "tiny_micro",
        "small_niche",
        "medium",
        "large_enterprise",
        "unknown",
    }
)


class PainPoint(Base):
    """
    Structured customer pain point discovered from permitted public discussions.
    Explicitly separates mention_count from estimated_unique_sources so repeated
    comments are never confused with unique customers.
    """

    __tablename__ = "pain_points"
    __table_args__ = (
        UniqueConstraint("owner_user_id", "canonical_key", name="uq_pain_points_owner_canonical_key"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    owner_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    canonical_key: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    problem_description: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(String(64), default="complaint", nullable=False, index=True)
    industry: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    # Full-spectrum size hint: tiny_micro | small_niche | medium | large_enterprise | unknown
    opportunity_size_hint: Mapped[str] = mapped_column(
        String(64), default="unknown", nullable=False, index=True
    )
    affected_segment: Mapped[str | None] = mapped_column(String(160), nullable=True)
    # Frequency of matching public mentions (NOT unique customer count).
    mention_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    estimated_unique_sources: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    severity: Mapped[str] = mapped_column(String(32), default="medium", nullable=False, index=True)
    existing_solutions_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    supporting_evidence_id: Mapped[int | None] = mapped_column(
        ForeignKey("evidence_sources.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    contradicting_evidence_id: Mapped[int | None] = mapped_column(
        ForeignKey("evidence_sources.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    product_id: Mapped[int | None] = mapped_column(
        ForeignKey("products.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    confidence: Mapped[float] = mapped_column(Float, default=0.55, nullable=False)
    verification_status: Mapped[str] = mapped_column(String(32), default="INFERRED", nullable=False)
    first_seen_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_seen_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    created_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
