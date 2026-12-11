"""add job thread archive and thread signal flags

Revision ID: dae739732f24
Revises: 6ca8e641512f
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "dae739732f24"
down_revision: str | None = "6ca8e641512f"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "job_thread_archive",
        sa.Column("job_id", sa.Text(), nullable=False),
        sa.Column("batch_id", sa.Text(), nullable=False),
        sa.Column("account_id", sa.Text(), nullable=True),
        sa.Column("thread_root_job_id", sa.Text(), nullable=False),
        sa.Column("parent_job_id", sa.Text(), nullable=True),
        sa.Column("step_key", sa.Text(), nullable=True),
        sa.Column("recipient", sa.Text(), nullable=False),
        sa.Column("recipient_name", sa.Text(), nullable=True),
        sa.Column("vars_json", sa.Text(), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("source_kind", sa.Text(), nullable=False),
        sa.Column("source_key", sa.Text(), nullable=True),
        sa.Column("source_index", sa.Integer(), nullable=False),
        sa.Column("message_id", sa.Text(), nullable=False),
        sa.Column("delivered_message_id", sa.Text(), nullable=True),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("sent_at", sa.Text(), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("archived_at", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("job_id"),
    )
    with op.batch_alter_table("job_thread_archive", schema=None) as batch_op:
        batch_op.create_index(
            "ix_job_thread_archive_root", ["thread_root_job_id"], unique=False
        )

    op.create_table(
        "thread_signal_archive",
        sa.Column("root_message_id", sa.Text(), nullable=False),
        sa.Column("reply", sa.Boolean(), nullable=False),
        sa.Column("bounce", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("root_message_id"),
    )


def downgrade() -> None:
    op.drop_table("thread_signal_archive")

    with op.batch_alter_table("job_thread_archive", schema=None) as batch_op:
        batch_op.drop_index("ix_job_thread_archive_root")

    op.drop_table("job_thread_archive")
