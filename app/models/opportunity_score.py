from sqlalchemy import Boolean, Float, ForeignKey, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class OpportunityScore(Base):
    """
    Per-criterion explainable score row belonging to an OpportunityEvaluation.
    When evidence is insufficient, is_unknown=True and score=None (never forced to 0 or max).
    """

    __tablename__ = "opportunity_scores"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    evaluation_id: Mapped[int] = mapped_column(
        ForeignKey("opportunity_evaluations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    criterion_key: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    max_score: Mapped[float] = mapped_column(Float, nullable=False)
    is_unknown: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    supporting_evidence_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    contradicting_evidence_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    missing_information: Mapped[str | None] = mapped_column(Text, nullable=True)
    confidence: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
