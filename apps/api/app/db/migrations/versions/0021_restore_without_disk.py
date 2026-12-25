"""A restore from PBS needs no external disk.

Revision ID: 0021_restore_without_disk
Revises: 0020_guest_restores
Create Date: 2026-12-25
"""

import sqlalchemy as sa
from alembic import op

revision = "0021_restore_without_disk"
down_revision = "0020_guest_restores"
branch_labels = None
depends_on = None


def _nullable(value: bool) -> None:
    for table in ("external_backup_runs", "guest_restores"):
        with op.batch_alter_table(table) as batch:
            batch.alter_column("disk_id", existing_type=sa.Integer(), nullable=value)


def upgrade() -> None:
    _nullable(True)


def downgrade() -> None:
    # The former version only knows runs of a disk.
    runs = sa.table("external_backup_runs", sa.column("id", sa.Integer), sa.column("disk_id", sa.Integer))
    restores = sa.table("guest_restores", sa.column("run_id", sa.Integer), sa.column("disk_id", sa.Integer))
    op.execute(restores.delete().where(restores.c.disk_id.is_(None)))
    op.execute(runs.delete().where(runs.c.disk_id.is_(None)))
    _nullable(False)
