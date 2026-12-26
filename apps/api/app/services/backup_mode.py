"""The choice of the backup mode in the first-run wizard: "direct" (without PBS) or
"pbs".

It belongs to the wizard on a new install only (`BACKUP_MODE_OPEN_KEY`, written at
the first start), until the wizard is finished or a disk is prepared. Every other
install keeps its mode for good, and the server refuses whatever the page sends.
"""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Mapping
from typing import Any

from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session

from app.core.config import BACKUP_MODE_DIRECT, BACKUP_MODE_PBS, invalidate_settings_cache
from app.models import AssetIgnore, BackupRunStatus, DirectDisk, DiskPreparationRun, ExternalBackupRun, ExternalDisk, VirtualMachine
from app.models.app_setting import AppSetting
from app.services import engine_watch
from app.services.settings_service import BACKUP_MODE_OPEN_KEY, PBS_MODE_API, SETTING_SPECS, load_overrides, update_settings

logger = logging.getLogger(__name__)

MODES = (BACKUP_MODE_PBS, BACKUP_MODE_DIRECT)
PRESELECTED_ENV = "PBO_BACKUP_MODE"
# Held by the choice and by the end of the wizard: one never happens inside the other.
lock = threading.RLock()

# What the operator types for PBS. PBS_MODE is not typed: "api" for every new install.
_PBS_KEYS = tuple(spec.key for spec in SETTING_SPECS if spec.group == "pbs" and spec.key != "PBS_MODE") + (
    "PBS_EXECUTION_VM_ID",
    "PBS_EXECUTION_VM_NODE",
)


class ModeRefused(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def is_open(db: Session) -> bool:
    """This install chose, or will choose, its mode in the wizard."""
    return db.get(AppSetting, BACKUP_MODE_OPEN_KEY) is not None


def chosen(db: Session) -> str | None:
    row = db.get(AppSetting, "BACKUP_MODE")
    return row.value if row is not None and row.value else None


def preselected(environ: Mapping[str, str] | None = None) -> str | None:
    """PBO_BACKUP_MODE, for an unattended install: it only ticks a box of the wizard."""
    value = (os.environ if environ is None else environ).get(PRESELECTED_ENV, "").strip().lower()
    return value if value in MODES else None


def _disk_prepared(db: Session) -> bool:
    on_pbs = or_(ExternalDisk.prepared_as_pbs_datastore.is_(True), ExternalDisk.pbs_backing_device.is_not(None))
    return any(
        db.scalar(query.limit(1)) is not None
        for query in (select(DirectDisk.disk_id), select(ExternalDisk.id).where(on_pbs), select(DiskPreparationRun.id))
    )


def locked(db: Session) -> str | None:
    """Why the mode cannot change any more (a code), or None."""
    from app.services.setup_wizard import setup_completed

    if not is_open(db) or setup_completed(db):
        return "mode_final"
    return "mode_disk_prepared" if _disk_prepared(db) else None


def state(db: Session) -> dict[str, Any]:
    from app.services.setup_wizard import setup_completed

    visible = is_open(db) and not setup_completed(db)
    return {
        "backup_mode": load_overrides(db).get("backup_mode", BACKUP_MODE_PBS) or None,
        "mode_step": visible,
        "mode_locked": locked(db) if visible else None,
        "preselected_mode": preselected() if visible and not chosen(db) else None,
    }


_REFUSALS = {
    "mode_final": "The backup mode of this installation is final.",
    "mode_disk_prepared": "A disk was prepared for the current backup mode: it cannot change any more.",
    "mode_busy": "PBO is reading or writing a backup: try again in a moment.",
}


def _refuse(code: str) -> None:
    raise ModeRefused(code, _REFUSALS[code])


def choose(db: Session, mode: str) -> str:
    """Stores the mode; everything of PBO works in this mode when it returns."""
    from app.services import sync_state
    from app.services.planning_scheduler import open_direct_plannings

    if mode not in MODES:
        raise ValueError(mode)
    with lock:
        reason = locked(db)
        current = chosen(db)
        if reason == "mode_final" or reason and mode != current:
            _refuse(reason)
        if mode == current:
            return mode
        running = select(ExternalBackupRun.id).where(ExternalBackupRun.status.in_([BackupRunStatus.PENDING, BackupRunStatus.RUNNING]))
        if sync_state.get_pbs_sync_state().sync_running or db.scalar(running.limit(1)) is not None:
            _refuse("mode_busy")
        db.rollback()  # no transaction stays open while the former watch ends
        with engine_watch.switch():
            try:
                _forget_pbs(db)
                db.merge(AppSetting(key="BACKUP_MODE", value=mode, is_secret=False))
                db.commit()
            except BaseException:
                db.rollback()
                raise
            finally:
                invalidate_settings_cache()
            _reset_memory()
            if mode == BACKUP_MODE_DIRECT:
                open_direct_plannings(db)  # otherwise done at the next start, on plannings already in use
        logger.info("Backup mode chosen in the setup wizard: %s", mode)
        return mode


def _forget_pbs(db: Session) -> None:
    """The connection to PBS, its secret, and what PBO read or deduced from it.
    The direct mode has nothing to forget before a disk is prepared: its key and its
    storage are made with the disk."""
    from app.services.datastore_health import HEALTH_KEY
    from app.services.infrastructure import INFRASTRUCTURE_REASON, configured_pbs_vmid
    from app.services.setup_wizard import forget_progress

    if (vmid := configured_pbs_vmid(db)) is not None:
        # Left out of the coverage by PBO because it was the PBS VM.
        db.execute(delete(AssetIgnore).where(AssetIgnore.vmid == str(vmid), AssetIgnore.reason == INFRASTRUCTURE_REASON))
    update_settings(db, {**dict.fromkeys(_PBS_KEYS), "PBS_MODE": PBS_MODE_API}, commit=False)
    db.execute(delete(AppSetting).where(AppSetting.key == HEALTH_KEY))
    db.execute(update(VirtualMachine).values(last_backup_at=None))
    forget_progress(db, "pbs")


def _reset_memory() -> None:
    from app.services import pbs_permissions, sync_state

    pbs_permissions.reset_cache()
    state = sync_state.get_pbs_sync_state()
    state.last_sync_at = state.last_error = None
