"""add website competitor associations

Revision ID: d1c5a998f2e4
Revises: e7a215d2b369
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d1c5a998f2e4"
down_revision: Union[str, Sequence[str], None] = "e7a215d2b369"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "website_competitors",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("primary_website_id", sa.Integer(), nullable=False),
        sa.Column("competitor_website_id", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["competitor_website_id"],
            ["websites.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["primary_website_id"],
            ["websites.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "primary_website_id",
            "competitor_website_id",
            name="uq_website_competitor_pair",
        ),
    )
    op.create_index(
        "ix_website_competitor_primary",
        "website_competitors",
        ["primary_website_id"],
        unique=False,
    )
    op.create_index(
        "ix_website_competitor_competitor",
        "website_competitors",
        ["competitor_website_id"],
        unique=False,
    )
    op.create_index(
        "ix_website_competitors_id",
        "website_competitors",
        ["id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_website_competitors_id",
        table_name="website_competitors",
    )
    op.drop_index(
        "ix_website_competitor_competitor",
        table_name="website_competitors",
    )
    op.drop_index(
        "ix_website_competitor_primary",
        table_name="website_competitors",
    )
    op.drop_table("website_competitors")
