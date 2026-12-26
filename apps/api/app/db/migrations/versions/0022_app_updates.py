"""Updates of PBO from its web UI.

Revision ID: 0022_app_updates
Revises: 0021_restore_without_disk
Create Date: 2026-12-26
"""

import sqlalchemy as sa
from alembic import op

revision = "0022_app_updates"
down_revision = "0021_restore_without_disk"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "app_updates",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("trigger", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("from_version", sa.String(length=128), nullable=False),
        sa.Column("to_version", sa.String(length=128), nullable=True),
        sa.Column("requested_by", sa.String(length=255), nullable=True),
        sa.Column("code", sa.String(length=64), nullable=True),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=False), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=False), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=False), nullable=True),
        sa.Column("seen_at", sa.DateTime(timezone=False), nullable=True),
    )
    op.create_index("ix_app_updates_status", "app_updates", ["status"])


def downgrade() -> None:
    op.drop_index("ix_app_updates_status", table_name="app_updates")
    op.drop_table("app_updates")
