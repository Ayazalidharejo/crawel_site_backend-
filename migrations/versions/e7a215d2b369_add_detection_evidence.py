"""add detection evidence and timestamps

Revision ID: e7a215d2b369
Revises: c4c6de3a1f7b
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e7a215d2b369"
down_revision: Union[str, Sequence[str], None] = "c4c6de3a1f7b"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "website_technologies",
        sa.Column("evidence", sa.JSON(), nullable=True),
    )
    op.add_column(
        "website_technologies",
        sa.Column("confidence", sa.Float(), nullable=True),
    )
    op.add_column(
        "website_technologies",
        sa.Column("confidence_level", sa.String(length=30), nullable=True),
    )
    op.add_column(
        "website_technologies",
        sa.Column("detection_source", sa.String(length=80), nullable=True),
    )
    op.add_column(
        "website_technologies",
        sa.Column(
            "first_detected_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )
    op.add_column(
        "website_technologies",
        sa.Column(
            "last_detected_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )

    op.add_column(
        "website_features",
        sa.Column("evidence", sa.JSON(), nullable=True),
    )
    op.add_column(
        "website_features",
        sa.Column("confidence", sa.Float(), nullable=True),
    )
    op.add_column(
        "website_features",
        sa.Column("confidence_level", sa.String(length=30), nullable=True),
    )
    op.add_column(
        "website_features",
        sa.Column("detection_source", sa.String(length=80), nullable=True),
    )
    op.add_column(
        "website_features",
        sa.Column(
            "first_detected_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )
    op.add_column(
        "website_features",
        sa.Column(
            "last_detected_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )
    op.execute(
        "UPDATE website_features "
        "SET first_detected_at = created_at "
        "WHERE first_detected_at IS NULL"
    )
    op.alter_column(
        "website_technologies",
        "first_detected_at",
        server_default=sa.text("now()"),
    )
    op.alter_column(
        "website_technologies",
        "last_detected_at",
        server_default=sa.text("now()"),
    )
    op.alter_column(
        "website_features",
        "first_detected_at",
        server_default=sa.text("now()"),
    )
    op.alter_column(
        "website_features",
        "last_detected_at",
        server_default=sa.text("now()"),
    )


def downgrade() -> None:
    op.drop_column("website_features", "last_detected_at")
    op.drop_column("website_features", "first_detected_at")
    op.drop_column("website_features", "detection_source")
    op.drop_column("website_features", "confidence_level")
    op.drop_column("website_features", "confidence")
    op.drop_column("website_features", "evidence")

    op.drop_column("website_technologies", "last_detected_at")
    op.drop_column("website_technologies", "first_detected_at")
    op.drop_column("website_technologies", "detection_source")
    op.drop_column("website_technologies", "confidence_level")
    op.drop_column("website_technologies", "confidence")
    op.drop_column("website_technologies", "evidence")
