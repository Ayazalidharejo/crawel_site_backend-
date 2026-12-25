"""add stored social, structured, image and sitemap metadata

Revision ID: 7ca62efc205d
Revises: 4d98a63271bc
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "7ca62efc205d"
down_revision: Union[str, Sequence[str], None] = "4d98a63271bc"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("pages", sa.Column("images", sa.JSON(), nullable=True))
    op.add_column(
        "pages",
        sa.Column("external_links", sa.JSON(), nullable=True),
    )
    op.add_column(
        "pages",
        sa.Column("twitter_card", sa.String(length=100), nullable=True),
    )
    op.add_column(
        "pages",
        sa.Column("twitter_title", sa.String(length=500), nullable=True),
    )
    op.add_column(
        "pages",
        sa.Column("twitter_description", sa.Text(), nullable=True),
    )
    op.add_column(
        "pages",
        sa.Column("twitter_image", sa.String(length=2048), nullable=True),
    )
    op.add_column(
        "pages",
        sa.Column("structured_data_types", sa.JSON(), nullable=True),
    )
    op.add_column(
        "pages",
        sa.Column(
            "structured_data_invalid_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )

    op.add_column(
        "crawl_history",
        sa.Column("sitemap_status", sa.String(length=30), nullable=True),
    )
    op.add_column(
        "crawl_history",
        sa.Column("sitemap_locations", sa.JSON(), nullable=True),
    )
    op.add_column(
        "crawl_history",
        sa.Column("sitemap_page_urls", sa.JSON(), nullable=True),
    )
    op.add_column(
        "crawl_history",
        sa.Column("sitemap_error", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("crawl_history", "sitemap_error")
    op.drop_column("crawl_history", "sitemap_page_urls")
    op.drop_column("crawl_history", "sitemap_locations")
    op.drop_column("crawl_history", "sitemap_status")

    op.drop_column("pages", "structured_data_invalid_count")
    op.drop_column("pages", "structured_data_types")
    op.drop_column("pages", "twitter_image")
    op.drop_column("pages", "twitter_description")
    op.drop_column("pages", "twitter_title")
    op.drop_column("pages", "twitter_card")
    op.drop_column("pages", "external_links")
    op.drop_column("pages", "images")
