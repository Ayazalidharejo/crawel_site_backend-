"""track robots.txt outcomes and skipped page counts

Revision ID: f7c38d91a2e4
Revises: c69d8ba46f32
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f7c38d91a2e4"
down_revision: Union[str, Sequence[str], None] = "c69d8ba46f32"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "crawl_history",
        sa.Column("pages_skipped", sa.Integer(), nullable=True),
    )
    op.add_column(
        "crawl_history",
        sa.Column("robots_status", sa.String(length=30), nullable=True),
    )
    op.execute("UPDATE crawl_history SET pages_skipped = 0")
    op.alter_column("crawl_history", "pages_skipped", nullable=False)

    op.add_column(
        "analysis_jobs",
        sa.Column("pages_skipped", sa.Integer(), nullable=True),
    )
    op.execute("UPDATE analysis_jobs SET pages_skipped = 0")
    op.alter_column("analysis_jobs", "pages_skipped", nullable=False)


def downgrade() -> None:
    op.drop_column("analysis_jobs", "pages_skipped")
    op.drop_column("crawl_history", "robots_status")
    op.drop_column("crawl_history", "pages_skipped")
