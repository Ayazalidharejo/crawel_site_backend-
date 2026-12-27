from sqlalchemy import DateTime, ForeignKey, Integer, JSON, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class BlueprintVersion(Base):
    """
    Immutable version history snapshot for a BusinessBlueprint whenever sections are
    edited or regenerated.
    """

    __tablename__ = "blueprint_versions"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    blueprint_id: Mapped[int] = mapped_column(
        ForeignKey("business_blueprints.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    change_note: Mapped[str] = mapped_column(String(255), default="Initial generation", nullable=False)
    sections_snapshot_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    financial_snapshot_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
