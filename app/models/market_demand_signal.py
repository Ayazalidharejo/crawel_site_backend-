from sqlalchemy import DateTime, Float, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

ALLOWED_DEMAND_SIGNAL_TYPES = frozenset(
    {
        "search_interest",
        "google_trends_rss",
        "autocomplete_suggestion",
        "public_discussion",
        "github_activity",
        "product_launch",
        "customer_feedback",
        "pricing_signal",
        "market_report",
        "unknown",
    }
)

ALLOWED_DATA_NATURES = frozenset(
    {
        "measured",
        "third_party_estimate",
        "search_interest",
        "discussion_frequency",
        "ai_inference",
        "unknown",
    }
)


class MarketDemandSignal(Base):
    """
    Provenance-tracked market demand signal across any industry and opportunity size.
    Explicitly records data_nature, methodology, and limitations so autocomplete or
    discussion counts are never confused with verified search volume or market size.
    """

    __tablename__ = "market_demand_signals"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    owner_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    signal_key: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    topic: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    industry: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    # Full-spectrum size: tiny_micro | small_niche | medium | large_enterprise | unknown
    opportunity_size: Mapped[str] = mapped_column(
        String(64), default="unknown", nullable=False, index=True
    )
    signal_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    # measured | third_party_estimate | search_interest | discussion_frequency | ai_inference | unknown
    data_nature: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    source_name: Mapped[str] = mapped_column(String(255), nullable=False)
    source_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    metric_label: Mapped[str] = mapped_column(String(160), nullable=False)
    metric_value_text: Mapped[str] = mapped_column(String(160), nullable=False)
    numeric_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    methodology: Mapped[str] = mapped_column(Text, nullable=False)
    limitations: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_source_id: Mapped[int | None] = mapped_column(
        ForeignKey("evidence_sources.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    confidence: Mapped[float] = mapped_column(Float, default=0.6, nullable=False)
    collected_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    created_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
