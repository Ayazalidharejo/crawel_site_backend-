from sqlalchemy import DateTime, Float, ForeignKey, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class CustomerSegment(Base):
    """
    Structured customer segment entity linked to one or more Products.
    Never claims inferred audiences are verified facts.
    """

    __tablename__ = "customer_segments"
    __table_args__ = (
        UniqueConstraint(
            "owner_user_id", "canonical_key", name="uq_customer_segments_owner_canonical_key"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    owner_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    canonical_key: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    industry: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    customer_type: Mapped[str] = mapped_column(String(64), default="Unknown", nullable=False)
    business_size: Mapped[str] = mapped_column(String(64), default="Unknown", nullable=False)
    source_provenance: Mapped[str | None] = mapped_column(String(255), nullable=True)
    confidence: Mapped[float] = mapped_column(Float, default=0.5, nullable=False)
    verification_status: Mapped[str] = mapped_column(String(32), default="INFERRED", nullable=False)
    created_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
