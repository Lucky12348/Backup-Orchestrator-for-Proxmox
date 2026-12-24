"""Disks kept on the Proxmox host (BACKUP_MODE=direct).

Revision ID: 0017_direct_disks
Revises: 0016_inbox
Create Date: 2026-12-24

One row per disk PBO prepared on the host: its UUIDs, its key (encrypted with
AUTH_SECRET_KEY), the Proxmox storage created for it and the operation in
progress. Empty in the "pbs" mode.
"""

import sqlalchemy as sa
from alembic import op

revision = "0017_direct_disks"
down_revision = "0016_inbox"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "direct_disks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("disk_id", sa.Integer(), sa.ForeignKey("external_disks.id"), nullable=False, unique=True),
        sa.Column("partuuid", sa.String(length=36), nullable=True),
        sa.Column("fs_uuid", sa.String(length=36), nullable=True),
        sa.Column("luks_uuid", sa.String(length=36), nullable=True),
        sa.Column("key_encrypted", sa.Text(), nullable=True),
        sa.Column("prepared_at", sa.DateTime(timezone=False), nullable=True),
        sa.Column("recovery_set_at", sa.DateTime(timezone=False), nullable=True),
        sa.Column("pending", sa.JSON(), nullable=True),
        sa.Column("mounted", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("volume_missing", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("storage_id", sa.String(length=64), nullable=True),
        sa.Column("storage_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("storage_error", sa.String(length=64), nullable=True),
        sa.Column("operation", sa.JSON(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("direct_disks")
