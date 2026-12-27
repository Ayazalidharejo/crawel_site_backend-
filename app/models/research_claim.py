from sqlalchemy import Column, DateTime, Float, ForeignKey, String, Table, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

# Allowed evidence classifications per Phase 2 specification.
ALLOWED_CLAIM_CLASSIFICATIONS = frozenset(
    {
        "VERIFIED FACT",
        "ESTIMATED",
        "INFERRED",
        "UNVERIFIED",
        "CONTRADICTED",
        "UNKNOWN",
    }
)

# Links research claims to supporting or contradicting evidence_sources.
claim_evidence_links = Table(
    "claim_evidence_links",
    Base.metadata,
    Column("claim_id", ForeignKey("research_claims.id", ondelete="CASCADE"), primary_key=True),
    Column(
        "evidence_source_id",
        ForeignKey("evidence_sources.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    # stance: "supporting" | "contradicting" | "neutral"
    Column("stance", String(32), nullable=False, default="supporting"),
)


class ResearchClaim(Base):
    """
    Structured research claim linked to supporting and/or contradicting EvidenceSources.
    Explicitly preserves disagreements between sources rather than silently picking one.
    """

    __tablename__ = "research_claims"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    owner_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    claim_key: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    claim_text: Mapped[str] = mapped_column(Text, nullable=False)
    # Must be one of ALLOWED_CLAIM_CLASSIFICATIONS.
    classification: Mapped[str] = mapped_column(
        String(32), default="UNVERIFIED", nullable=False, index=True
    )
    confidence: Mapped[float] = mapped_column(Float, default=0.5, nullable=False)
    supporting_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    contradicting_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    website_id: Mapped[int | None] = mapped_column(
        ForeignKey("websites.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    company_id: Mapped[int | None] = mapped_column(
        ForeignKey("companies.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    product_id: Mapped[int | None] = mapped_column(
        ForeignKey("products.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    first_recorded_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_verified_at: Mapped[DateTime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
