"""add thread state

Revision ID: 6ffe43193339
Revises: 8c33bb3dea09
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "6ffe43193339"
down_revision: str | None = "8c33bb3dea09"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "thread_state",
        sa.Column("thread_id", sa.Text(), nullable=False),
        sa.Column("read_at", sa.Text(), nullable=True),
        sa.Column("handled_at", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("thread_id"),
    )


def downgrade() -> None:
    op.drop_table("thread_state")
