from sqlalchemy import Boolean, DateTime, Float, ForeignKey, JSON, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

ALLOWED_OPPORTUNITY_SIZES = frozenset(
    {
        "tiny_micro",
        "small_niche",
        "medium",
        "large_enterprise",
        "unknown",
    }
)

ALLOWED_COMPLEXITY_LEVELS = frozenset({"low", "medium", "high", "unknown"})


class Opportunity(Base):
    """
    Evidence-backed business opportunity across the full size spectrum
    (tiny_micro -> small_niche -> medium -> large_enterprise).
    Opportunity size is stored independently from budget, complexity, and revenue potential.
    """

    __tablename__ = "opportunities"
    __table_args__ = (
        UniqueConstraint("owner_user_id", "canonical_key", name="uq_opportunities_owner_canonical_key"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    owner_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    canonical_key: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    industry: Mapped[str] = mapped_column(String(120), default="General", nullable=False, index=True)
    category: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    subcategory: Mapped[str | None] = mapped_column(String(120), nullable=True)
    problem_statement: Mapped[str] = mapped_column(Text, nullable=False)
    proposed_solution: Mapped[str] = mapped_column(Text, nullable=False)
    target_segments_json: Mapped[list | None] = mapped_column(JSON, nullable=True)

    # Full-spectrum size classification (separate from budget & complexity).
    opportunity_size: Mapped[str] = mapped_column(
        String(64), default="unknown", nullable=False, index=True
    )
    business_model: Mapped[str] = mapped_column(
        String(120), default="Unknown", nullable=False, index=True
    )

    # Budget, effort & feasibility (explicitly UNKNOWN when evidence is insufficient).
    initial_investment_range: Mapped[str] = mapped_column(
        String(120), default="UNKNOWN", nullable=False, index=True
    )
    currency: Mapped[str] = mapped_column(String(16), default="USD", nullable=False)
    development_complexity: Mapped[str] = mapped_column(
        String(32), default="unknown", nullable=False, index=True
    )
    required_skills_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    solo_founder_feasible: Mapped[bool | None] = mapped_column(Boolean, nullable=True, index=True)
    team_requirements: Mapped[str] = mapped_column(String(160), default="UNKNOWN", nullable=False)
    estimated_effort: Mapped[str] = mapped_column(String(120), default="UNKNOWN", nullable=False)
    operational_complexity: Mapped[str] = mapped_column(String(32), default="unknown", nullable=False)
    acquisition_difficulty: Mapped[str] = mapped_column(String(32), default="unknown", nullable=False)
    monetization_options_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    revenue_potential_notes: Mapped[str] = mapped_column(Text, default="UNKNOWN", nullable=False)
    risks_and_unknowns_json: Mapped[list | None] = mapped_column(JSON, nullable=True)

    # Traceable links to Phase 2 & Phase 3 intelligence records.
    related_product_ids_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    related_pain_point_ids_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    related_competitor_ids_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    related_demand_signal_ids_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    evidence_source_ids_json: Mapped[list | None] = mapped_column(JSON, nullable=True)

    status: Mapped[str] = mapped_column(String(32), default="discovered", nullable=False, index=True)
    confidence: Mapped[float] = mapped_column(Float, default=0.5, nullable=False)
    first_discovered_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_evaluated_at: Mapped[DateTime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
