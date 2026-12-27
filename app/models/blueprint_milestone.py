from sqlalchemy import DateTime, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

ALLOWED_MILESTONE_HORIZONS = frozenset(
    {"first_7_days", "first_30_days", "first_60_days", "first_90_days", "long_term"}
)
ALLOWED_MILESTONE_STATUSES = frozenset({"planned", "in_progress", "completed"})


class BlueprintMilestone(Base):
    """
    Actionable execution roadmap milestone belonging to a BusinessBlueprint.
    Keeps proposed milestones ('planned') strictly separate from completed work ('completed').
    """

    __tablename__ = "blueprint_milestones"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    blueprint_id: Mapped[int] = mapped_column(
        ForeignKey("business_blueprints.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    horizon: Mapped[str] = mapped_column(String(32), default="first_7_days", nullable=False, index=True)
    task: Mapped[str] = mapped_column(String(255), nullable=False)
    priority: Mapped[str] = mapped_column(String(32), default="high", nullable=False)
    estimated_effort: Mapped[str] = mapped_column(String(120), default="UNKNOWN", nullable=False)
    dependencies_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    expected_outcome: Mapped[str] = mapped_column(Text, nullable=False)
    success_criteria: Mapped[str] = mapped_column(Text, nullable=False)
    required_resources: Mapped[str] = mapped_column(String(255), default="Founder time", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="planned", nullable=False, index=True)
    created_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
