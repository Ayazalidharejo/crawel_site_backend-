"""add persistent website analysis jobs

Revision ID: b4de92f15a10
Revises: a49fd319c405
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b4de92f15a10"
down_revision: Union[str, Sequence[str], None] = "a49fd319c405"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "analysis_jobs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("website_id", sa.Integer(), nullable=False),
        sa.Column("active_website_id", sa.Integer(), nullable=True),
        sa.Column("job_type", sa.String(length=30), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("progress", sa.Integer(), nullable=False),
        sa.Column("progress_message", sa.String(length=255), nullable=True),
        sa.Column("pages_discovered", sa.Integer(), nullable=False),
        sa.Column("pages_processed", sa.Integer(), nullable=False),
        sa.Column("pages_failed", sa.Integer(), nullable=False),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False),
        sa.Column("result", sa.JSON(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["active_website_id"],
            ["websites.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["website_id"],
            ["websites.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "active_website_id",
            name="uq_analysis_jobs_active_website",
        ),
    )
    op.create_index(
        "ix_analysis_jobs_id",
        "analysis_jobs",
        ["id"],
        unique=False,
    )
    op.create_index(
        "ix_analysis_jobs_website_id",
        "analysis_jobs",
        ["website_id"],
        unique=False,
    )
    op.create_index(
        "ix_analysis_jobs_status",
        "analysis_jobs",
        ["status"],
        unique=False,
    )
    op.create_index(
        "ix_analysis_jobs_website_created",
        "analysis_jobs",
        ["website_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_analysis_jobs_website_created",
        table_name="analysis_jobs",
    )
    op.drop_index("ix_analysis_jobs_status", table_name="analysis_jobs")
    op.drop_index("ix_analysis_jobs_website_id", table_name="analysis_jobs")
    op.drop_index("ix_analysis_jobs_id", table_name="analysis_jobs")
    op.drop_table("analysis_jobs")
