
from sqlalchemy import DateTime, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Website(Base):
    """
    Stores the central record of every discovered website.

    A website is stored only once using its unique domain.
    Different crawling and analysis runs will be stored
    separately in their respective history tables.
    """

    __tablename__ = "websites"

    # Unique identifier for each website.
    id: Mapped[int] = mapped_column(
        primary_key=True,
        index=True,
    )

    # Website's registered domain, used to prevent duplicates.
    domain: Mapped[str] = mapped_column(
        String(255),
        unique=True,
        index=True,
        nullable=False,
    )

    # Main website URL, including its protocol.
    url: Mapped[str] = mapped_column(
        String(2048),
        nullable=False,
    )

    owner_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )

    # Website's publicly known name.
    name: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )

    # Short description of the website's purpose.
    description: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    # Tracks the website's current discovery and analysis status.
    status: Mapped[str] = mapped_column(
        String(50),
        default="discovered",
        nullable=False,
    )

    # Records the most recent completed analysis time.
    last_analyzed_at: Mapped[DateTime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # Automatically record when the website was first discovered.
    created_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    # Automatically update when website information changes.
    updated_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
