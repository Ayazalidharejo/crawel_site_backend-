"""add separate empty-alt image count

Revision ID: c4c6de3a1f7b
Revises: fa88990adc71
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c4c6de3a1f7b"
down_revision: Union[str, Sequence[str], None] = "fa88990adc71"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "pages",
        sa.Column("images_empty_alt", sa.Integer(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("pages", "images_empty_alt")
