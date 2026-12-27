from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, JSON, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

ALLOWED_EXPERIMENT_TYPES = frozenset(
    {
        "customer_interview",
        "landing_page",
        "waitlist",
        "prototype",
        "pricing_test",
        "competitor_check",
        "other",
    }
)

ALLOWED_EXPERIMENT_STATUSES = frozenset({"planned", "running", "completed", "cancelled"})


class ValidationExperiment(Base):
    """
    Planned or running real-world validation experiment for an Opportunity.
    Strictly separated from actual recorded ValidationResults.
    Generating a plan NEVER marks an opportunity as validated.
    """

    __tablename__ = "validation_experiments"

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
    experiment_type: Mapped[str] = mapped_column(
        String(64), default="customer_interview", nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    hypothesis: Mapped[str] = mapped_column(Text, nullable=False)
    target_customer_profile: Mapped[str] = mapped_column(Text, nullable=False)
    interview_questions_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    success_criteria: Mapped[str] = mapped_column(Text, nullable=False)
    failure_criteria: Mapped[str] = mapped_column(Text, nullable=False)
    timeline_days: Mapped[int] = mapped_column(Integer, default=14, nullable=False)
    # planned | running | completed | cancelled
    status: Mapped[str] = mapped_column(String(32), default="planned", nullable=False, index=True)
    # True while this is only a generated plan; set to False only when real results are recorded.
    is_hypothetical_plan: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
