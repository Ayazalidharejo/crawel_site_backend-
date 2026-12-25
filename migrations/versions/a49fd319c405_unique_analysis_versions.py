"""enforce unique per-website analysis versions

Revision ID: a49fd319c405
Revises: d1c5a998f2e4
"""
from typing import Sequence, Union

from alembic import op


revision: str = "a49fd319c405"
down_revision: Union[str, Sequence[str], None] = "d1c5a998f2e4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_unique_constraint(
        "uq_analysis_website_version",
        "analyses",
        ["website_id", "version"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_analysis_website_version",
        "analyses",
        type_="unique",
    )
