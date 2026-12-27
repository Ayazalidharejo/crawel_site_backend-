from sqlalchemy import DateTime, Float, ForeignKey, JSON, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class OpportunityEvaluation(Base):
    """
    Immutable historical evaluation snapshot for an Opportunity.
    Stores the exact algorithm_version and weights_snapshot_json used so future
    weight changes never alter historical evaluations.
    """

    __tablename__ = "opportunity_evaluations"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    opportunity_id: Mapped[int] = mapped_column(
        ForeignKey("opportunities.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    algorithm_version: Mapped[str] = mapped_column(String(32), nullable=False)
    weights_snapshot_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    # Total score across evaluated (non-unknown) criteria; None if no criteria could be scored.
    total_score: Mapped[float | None] = mapped_column(Float, nullable=True, index=True)
    max_evaluated_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    max_possible_score: Mapped[float] = mapped_column(Float, default=100.0, nullable=False)
    # Kept strictly separate from total_score.
    evidence_confidence: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    evidence_completeness: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    missing_evidence_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    negative_evidence_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    summary_explanation: Mapped[str] = mapped_column(Text, nullable=False)
    evaluated_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
