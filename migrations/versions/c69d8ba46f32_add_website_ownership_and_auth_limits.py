"""add website ownership and auth throttling

Revision ID: c69d8ba46f32
Revises: b4de92f15a10
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c69d8ba46f32"
down_revision: Union[str, Sequence[str], None] = "b4de92f15a10"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "websites",
        sa.Column("owner_user_id", sa.Integer(), nullable=True),
    )
    op.create_foreign_key(
        "fk_websites_owner_user_id_users",
        "websites",
        "users",
        ["owner_user_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "ix_websites_owner_user_id",
        "websites",
        ["owner_user_id"],
        unique=False,
    )

    op.create_table(
        "auth_attempts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(length=20), nullable=False),
        sa.Column("email_hash", sa.String(length=64), nullable=False),
        sa.Column("ip_hash", sa.String(length=64), nullable=False),
        sa.Column("succeeded", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_auth_attempts_id", "auth_attempts", ["id"])
    op.create_index("ix_auth_attempts_action", "auth_attempts", ["action"])
    op.create_index(
        "ix_auth_attempts_created_at",
        "auth_attempts",
        ["created_at"],
    )
    op.create_index(
        "ix_auth_attempts_email_time",
        "auth_attempts",
        ["email_hash", "created_at"],
    )
    op.create_index(
        "ix_auth_attempts_ip_time",
        "auth_attempts",
        ["ip_hash", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_auth_attempts_ip_time", table_name="auth_attempts")
    op.drop_index("ix_auth_attempts_email_time", table_name="auth_attempts")
    op.drop_index("ix_auth_attempts_created_at", table_name="auth_attempts")
    op.drop_index("ix_auth_attempts_action", table_name="auth_attempts")
    op.drop_index("ix_auth_attempts_id", table_name="auth_attempts")
    op.drop_table("auth_attempts")

    op.drop_index("ix_websites_owner_user_id", table_name="websites")
    op.drop_constraint(
        "fk_websites_owner_user_id_users",
        "websites",
        type_="foreignkey",
    )
    op.drop_column("websites", "owner_user_id")
