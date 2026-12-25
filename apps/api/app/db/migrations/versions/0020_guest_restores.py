"""VMs and containers restored by a run; time of the last eject of a disk.

Revision ID: 0020_guest_restores
Revises: 0019_verify_retention
Create Date: 2026-12-25

One row per restore run: the backup, the machine it becomes, the Proxmox task
and what is left after a failure.
"""

import sqlalchemy as sa
from alembic import op

revision = "0020_guest_restores"
down_revision = "0019_verify_retention"
branch_labels = None
depends_on = None


def _at(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=False), nullable=True)


def upgrade() -> None:
    op.add_column("external_disks", _at("ejected_at"))
    op.add_column("external_backup_runs", sa.Column("restore", sa.Boolean(), nullable=True))
    op.create_table(
        "guest_restores",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("run_id", sa.Integer(), sa.ForeignKey("external_backup_runs.id"), nullable=True),
        sa.Column("disk_id", sa.Integer(), sa.ForeignKey("external_disks.id"), nullable=False),
        sa.Column("partuuid", sa.String(length=36), nullable=True),
        sa.Column("file_name", sa.String(length=128), nullable=False),
        sa.Column("copy_id", sa.Integer(), nullable=True),
        sa.Column("guest", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=True),
        sa.Column("vmid", sa.String(length=9), nullable=False),
        sa.Column("replace", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("storage", sa.String(length=100), nullable=True),
        sa.Column("confirm_name", sa.String(length=255), nullable=True),
        sa.Column("snapshots", sa.JSON(), nullable=True),
        sa.Column("unique", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="waiting"),
        _at("launching_at"),
        sa.Column("upid", sa.String(length=255), nullable=True),
        sa.Column("log_line", sa.Integer(), nullable=False, server_default="0"),
        _at("started_at"),
        _at("finished_at"),
        sa.Column("before", sa.JSON(), nullable=True),
        sa.Column("volumes", sa.JSON(), nullable=True),
        sa.Column("outcome", sa.String(length=16), nullable=True),
        sa.Column("commands", sa.JSON(), nullable=True),
        sa.Column("clean_pending", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("code", sa.String(length=64), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("written_bytes", sa.BigInteger(), nullable=True),
        sa.Column("percent", sa.Float(), nullable=True),
        sa.Column("speed", sa.String(length=64), nullable=True),
        sa.Column("sha256", sa.String(length=64), nullable=True),
        sa.Column("verify_result", sa.String(length=16), nullable=True),
        sa.Column("verify_code", sa.String(length=64), nullable=True),
        _at("verified_at"),
    )
    op.create_index("ix_guest_restores_run_id", "guest_restores", ["run_id"])
    op.create_index("ix_guest_restores_disk_id", "guest_restores", ["disk_id"])


def downgrade() -> None:
    # The former version would take a restore for a backup of the whole disk.
    op.execute("DELETE FROM guest_restores")
    runs = sa.table("external_backup_runs", sa.column("id", sa.Integer), sa.column("restore", sa.Boolean))
    planned = sa.table("scheduled_backup_runs", sa.column("backup_run_id", sa.Integer))
    restores = sa.select(runs.c.id).where(runs.c.restore.is_(True))
    op.execute(planned.update().where(planned.c.backup_run_id.in_(restores)).values(backup_run_id=None))
    op.execute(runs.delete().where(runs.c.restore.is_(True)))
    op.drop_table("guest_restores")
    op.drop_column("external_backup_runs", "restore")
    op.drop_column("external_disks", "ejected_at")
