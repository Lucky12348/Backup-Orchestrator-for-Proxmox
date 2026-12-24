"""VMs and containers copied by a run (BACKUP_MODE=direct).

Revision ID: 0018_direct_copies
Revises: 0017_direct_disks
Create Date: 2026-12-24

One row per machine and per run: the vzdump task that copies it, the file it
writes and its result. Empty in the "pbs" mode.
"""

import sqlalchemy as sa
from alembic import op

revision = "0018_direct_copies"
down_revision = "0017_direct_disks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "direct_copies",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("run_id", sa.Integer(), sa.ForeignKey("external_backup_runs.id"), nullable=True),
        sa.Column("disk_id", sa.Integer(), sa.ForeignKey("external_disks.id"), nullable=False),
        sa.Column("partuuid", sa.String(length=36), nullable=True),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("guest", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="waiting"),
        sa.Column("launching_at", sa.DateTime(timezone=False), nullable=True),
        sa.Column("upid", sa.String(length=255), nullable=True),
        sa.Column("log_line", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("started_at", sa.DateTime(timezone=False), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=False), nullable=True),
        sa.Column("file_name", sa.String(length=128), nullable=True),
        sa.Column("unfinished", sa.JSON(), nullable=True),
        sa.Column("clean_pending", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("written_bytes", sa.BigInteger(), nullable=True),
        sa.Column("used_before", sa.BigInteger(), nullable=True),
        sa.Column("percent", sa.Float(), nullable=True),
        sa.Column("speed", sa.String(length=64), nullable=True),
        sa.Column("code", sa.String(length=64), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("excluded", sa.JSON(), nullable=True),
    )
    op.create_index("ix_direct_copies_run_id", "direct_copies", ["run_id"])
    op.create_index("ix_direct_copies_disk_id", "direct_copies", ["disk_id"])


def downgrade() -> None:
    op.drop_table("direct_copies")
