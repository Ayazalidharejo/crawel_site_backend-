from sqlalchemy import DateTime, ForeignKey, Integer, JSON, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

ALLOWED_BLUEPRINT_STATUSES = frozenset(
    {"draft", "generated", "under_review", "approved", "in_progress", "completed", "archived"}
)


class BusinessBlueprint(Base):
    """
    Evidence-backed Business & MVP Blueprint generated from an existing Opportunity.
    Adapts sections to the opportunity's industry, business model, complexity, and size
    (e.g. non-software local services omit irrelevant software architecture sections).
    """

    __tablename__ = "business_blueprints"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    owner_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    opportunity_id: Mapped[int] = mapped_column(
        ForeignKey("opportunities.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="generated", nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    industry: Mapped[str] = mapped_column(String(120), default="General", nullable=False)
    opportunity_size: Mapped[str] = mapped_column(String(64), default="unknown", nullable=False)
    # Adaptive dictionary of blueprint sections keyed by section slug.
    sections_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    # Explicit financial assumptions distinguishing verified/estimated/founder/unknown.
    financial_assumptions_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    evidence_source_ids_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    missing_evidence_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    executive_summary: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
