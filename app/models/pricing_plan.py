from sqlalchemy import Boolean, DateTime, Float, ForeignKey, JSON, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class PricingPlan(Base):
    """
    Structured pricing plan observation for a Product.
    Preserves original price_text and supports historical observations (is_current=False)
    rather than overwriting prior pricing evidence.
    """

    __tablename__ = "pricing_plans"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    plan_name: Mapped[str] = mapped_column(String(160), nullable=False)
    # Always preserve the exact raw price string observed on the source page.
    price_text: Mapped[str] = mapped_column(String(160), nullable=False)
    # Only populated when price_text can be safely normalized to a numeric amount.
    normalized_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    currency: Mapped[str | None] = mapped_column(String(16), nullable=True)
    billing_cycle: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_free_plan: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    has_free_trial: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    features_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    source_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    # Keeps historical pricing observations intact when pricing changes over time.
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    confidence: Mapped[float] = mapped_column(Float, default=0.5, nullable=False)
    verification_status: Mapped[str] = mapped_column(String(32), default="INFERRED", nullable=False)
    first_observed_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_verified_at: Mapped[DateTime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
