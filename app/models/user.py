
from sqlalchemy import Boolean, DateTime, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class User(Base):
    """
    Stores registered Get Idea platform users.

    Passwords are never stored directly. Only secure password
    hashes will be saved in the password_hash column.
    """

    __tablename__ = "users"

    # Unique identifier for each user.
    id: Mapped[int] = mapped_column(
        primary_key=True,
        index=True,
    )

    # Email is used as the user's unique login identity.
    email: Mapped[str] = mapped_column(
        String(255),
        unique=True,
        index=True,
        nullable=False,
    )

    # Store a password hash, never the original password.
    password_hash: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )

    # Account status allows administrators to disable accounts.
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        nullable=False,
    )

    # Automatically record when the account is created.
    created_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    # Automatically update this timestamp when the record changes.
    updated_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
