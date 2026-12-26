"""The gate an update of PBO closes: nothing new starts until it is over.

Closed = a row of `app_updates` is waiting, requested or running. It lives in the
database, so it survives a restart of PBO, and `update` (another process, see
app/update_cli.py) closes it the same way as the web UI.

No window between "nothing runs" and "nothing may start": whoever starts an
operation calls `assert_open` in the transaction that records it, whoever closes
the gate calls `hold` before looking at what runs. Both take the same PostgreSQL
lock until their commit. (SQLite, tests only: one writer at a time anyway.)
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import or_, select, text
from sqlalchemy.orm import Session

from app.models import AppUpdate, BackupRunStatus, DirectDisk, ExternalBackupRun, ExternalDisk

LOCK_ID = 0x50424F  # "PBO"
OPEN_STATUSES = ("waiting", "requested", "running")
CODE = "update_in_progress"
MESSAGE = "PBO is about to be updated: nothing new starts until it is over."


def hold(db: Session) -> None:
    """Until the end of the transaction: nobody starts an operation nor closes the gate."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": LOCK_ID})


def current(db: Session) -> AppUpdate | None:
    """The update that keeps the gate closed."""
    return db.scalar(select(AppUpdate).where(AppUpdate.status.in_(OPEN_STATUSES)).order_by(AppUpdate.id.desc()).limit(1))


def assert_open(db: Session) -> None:
    """Call it in the transaction that records the new operation, just before."""
    hold(db)
    if current(db) is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"code": CODE, "message": MESSAGE})


def operations(db: Session) -> list[dict[str, Any]]:
    """What an update would cut: runs of every kind (a backup, a verification, a
    restore, an eject…) and the work on a disk of the direct mode."""
    from app.services.run_log import run_kind

    found: list[dict[str, Any]] = []
    active = (BackupRunStatus.PENDING, BackupRunStatus.RUNNING)
    for run in db.scalars(select(ExternalBackupRun).where(ExternalBackupRun.status.in_(active)).order_by(ExternalBackupRun.id)):
        disk = db.get(ExternalDisk, run.disk_id) if run.disk_id else None
        found.append({"kind": run_kind(run, disk), "run_id": run.id, "disk_id": run.disk_id, "disk": disk.display_name if disk else None})
    seen = {item["disk_id"] for item in found}
    for row in db.scalars(select(DirectDisk)):
        operation = row.operation or {}
        # The mount or the eject of a run is part of that run.
        if operation.get("status") == "running" and row.disk_id not in seen:
            found.append({"kind": str(operation.get("kind")), "run_id": None, "disk_id": row.disk_id, "disk": row.disk.display_name})
    return found


def extended_deadline(db: Session, start: datetime, end: datetime, now: datetime) -> datetime:
    """End of a planned window, moved by the time updates took from it: a backup
    due while PBO was being updated starts after it and is not missed."""
    deadline = end
    for row in db.scalars(
        select(AppUpdate)
        .where(AppUpdate.created_at < now, or_(AppUpdate.finished_at.is_(None), AppUpdate.finished_at > start))
        .order_by(AppUpdate.created_at)
    ):
        if row.created_at >= deadline:
            break
        if row.finished_at is None:
            return max(deadline, now + timedelta(seconds=1))  # still closed: nothing can be late yet
        deadline += row.finished_at - max(row.created_at, start)
    return deadline
