"""Бонусные дни в рассылке

Revision ID: 0029
Revises: 0028
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0029"
down_revision: str | None = "0028"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("broadcasts") as batch:
        batch.add_column(
            sa.Column("bonus_days", sa.Integer(), nullable=False, server_default="0")
        )
        batch.add_column(
            sa.Column(
                "bonus_granted_count", sa.Integer(), nullable=False, server_default="0"
            )
        )
        batch.add_column(
            sa.Column(
                "bonus_skipped_count", sa.Integer(), nullable=False, server_default="0"
            )
        )
        batch.add_column(
            sa.Column(
                "bonus_failed_count", sa.Integer(), nullable=False, server_default="0"
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("broadcasts") as batch:
        batch.drop_column("bonus_failed_count")
        batch.drop_column("bonus_skipped_count")
        batch.drop_column("bonus_granted_count")
        batch.drop_column("bonus_days")
