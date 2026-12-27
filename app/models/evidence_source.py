from sqlalchemy import Boolean, DateTime, Float, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class EvidenceSource(Base):
    """
    Centralized raw evidence record preserving original source excerpts separately from
    sanitized/prompt-injection-safe text and AI interpretations.
    """

    __tablename__ = "evidence_sources"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    owner_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    # SHA-256 hash of (source_url + raw_excerpt) for duplicate evidence detection.
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    source_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    source_type: Mapped[str] = mapped_column(String(64), default="webpage", nullable=False, index=True)
    source_name: Mapped[str] = mapped_column(String(255), nullable=False)
    # Original untouched excerpt preserved for auditability.
    raw_excerpt: Mapped[str] = mapped_column(Text, nullable=False)
    # Sanitized copy safe for downstream AI consumption (never overwrites raw_excerpt).
    sanitized_excerpt: Mapped[str] = mapped_column(Text, nullable=False)
    # True if prompt-injection or untrusted instruction patterns were detected in raw_excerpt.
    contains_untrusted_instructions: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    publication_date: Mapped[DateTime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    collected_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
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
    reliability_score: Mapped[float] = mapped_column(Float, default=0.6, nullable=False)
    verification_status: Mapped[str] = mapped_column(String(32), default="UNVERIFIED", nullable=False)
    created_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
