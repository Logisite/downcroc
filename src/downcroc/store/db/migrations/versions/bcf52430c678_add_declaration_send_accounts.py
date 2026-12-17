"""add declaration send accounts

Revision ID: bcf52430c678
Revises: dae739732f24
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "bcf52430c678"
down_revision: str | None = "dae739732f24"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    with op.batch_alter_table("batch_followup_declarations", schema=None) as batch_op:
        batch_op.add_column(sa.Column("send_accounts_json", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("batch_followup_declarations", schema=None) as batch_op:
        batch_op.drop_column("send_accounts_json")
