"""Machines deleted in Proxmox; verification and retention of the direct copies.

Revision ID: 0019_verify_retention
Revises: 0018_direct_copies
Create Date: 2026-12-24
"""

import sqlalchemy as sa
from alembic import op

revision = "0019_verify_retention"
down_revision = "0018_direct_copies"
branch_labels = None
depends_on = None

COPY_COLUMNS = (
    ("removed_at", sa.DateTime(timezone=False)),
    ("sha256", sa.String(length=64)),
    ("verify_result", sa.String(length=16)),
    ("verify_code", sa.String(length=64)),
    ("verified_at", sa.DateTime(timezone=False)),
)
COPY_FLAGS = ("protected", "log_pending")


def upgrade() -> None:
    op.add_column("virtual_machines", sa.Column("removed_at", sa.DateTime(timezone=False), nullable=True))
    for name, kind in COPY_COLUMNS:
        op.add_column("direct_copies", sa.Column(name, kind, nullable=True))
    for name in COPY_FLAGS:
        op.add_column("direct_copies", sa.Column(name, sa.Boolean(), nullable=False, server_default=sa.false()))
    # The .log files of the failed copies made before this version are still on the disks.
    copies = sa.table("direct_copies", sa.column("log_pending", sa.Boolean), sa.column("status", sa.String), sa.column("upid", sa.String))
    op.execute(
        copies.update()
        .where(copies.c.status.in_(("failed", "cancelled", "interrupted")), copies.c.upid.is_not(None))
        .values(log_pending=sa.true())
    )


def downgrade() -> None:
    for name in (*COPY_FLAGS, *(name for name, _kind in reversed(COPY_COLUMNS))):
        op.drop_column("direct_copies", name)
    op.drop_column("virtual_machines", "removed_at")
