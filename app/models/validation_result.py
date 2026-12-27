from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, JSON, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

ALLOWED_VALIDATION_OUTCOMES = frozenset(
    {"confirmed", "partially_confirmed", "rejected", "inconclusive"}
)

ALLOWED_VALIDATION_RECOMMENDATIONS = frozenset(
    {"continue", "pivot", "stop", "gather_more_evidence"}
)


class ValidationResult(Base):
    """
    Actual real-world experiment outcome recorded manually by the founder.
    Never fabricated by AI; only real recorded results can support a 'validated' status.
    """

    __tablename__ = "validation_results"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    owner_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    experiment_id: Mapped[int] = mapped_column(
        ForeignKey("validation_experiments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    opportunity_id: Mapped[int] = mapped_column(
        ForeignKey("opportunities.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    outcome: Mapped[str] = mapped_column(String(32), default="inconclusive", nullable=False, index=True)
    problem_confirmed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    willingness_to_pay_confirmed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    participants_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    key_objections_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    contradicting_evidence_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    actual_notes: Mapped[str] = mapped_column(Text, nullable=False)
    recommendation: Mapped[str] = mapped_column(
        String(32), default="gather_more_evidence", nullable=False
    )
    evidence_source_id: Mapped[int | None] = mapped_column(
        ForeignKey("evidence_sources.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    recorded_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    created_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
