"""add job client request id

Revision ID: c2ce5cd4f7ac
Revises: 96073f83071c
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "c2ce5cd4f7ac"
down_revision: str | None = "96073f83071c"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    with op.batch_alter_table("jobs", schema=None) as batch_op:
        batch_op.add_column(sa.Column("client_request_id", sa.Text(), nullable=True))
        batch_op.create_index(
            "ux_jobs_client_request_id",
            ["client_request_id"],
            unique=True,
            sqlite_where=sa.text("client_request_id IS NOT NULL"),
        )


def downgrade() -> None:
    with op.batch_alter_table("jobs", schema=None) as batch_op:
        batch_op.drop_index("ux_jobs_client_request_id")
        batch_op.drop_column("client_request_id")
