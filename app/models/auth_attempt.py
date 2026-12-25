from datetime import datetime

from sqlalchemy import Boolean, DateTime, Index, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class AuthAttempt(Base):
    """Keep pseudonymous, time-bounded authentication rate-limit evidence."""

    __tablename__ = "auth_attempts"
    __table_args__ = (
        Index("ix_auth_attempts_email_time", "email_hash", "created_at"),
        Index("ix_auth_attempts_ip_time", "ip_hash", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)

    action: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        index=True,
    )

    email_hash: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )

    ip_hash: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )

    succeeded: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
        index=True,
    )
