"""add failed page count to crawl history

Revision ID: 4d98a63271bc
Revises: f7c38d91a2e4
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "4d98a63271bc"
down_revision: Union[str, Sequence[str], None] = "f7c38d91a2e4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "crawl_history",
        sa.Column("pages_failed", sa.Integer(), nullable=True),
    )
    op.execute("UPDATE crawl_history SET pages_failed = 0")
    op.alter_column("crawl_history", "pages_failed", nullable=False)


def downgrade() -> None:
    op.drop_column("crawl_history", "pages_failed")
