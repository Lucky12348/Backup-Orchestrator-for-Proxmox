"""BACKUP_MODE=direct: the USB disk stays on the Proxmox host.

The disk (mount, eject, removal without eject, watch) is in
services/direct_disks.py, the copy with vzdump in services/direct_backup.py, the
room and the contents in services/direct_contents.py, the verification in
services/direct_verify.py, the retention in services/direct_retention.py, the
restore in services/direct_restore.py and services/guest_restores.py. This class
only says which of them does each step. There is no repair: a damaged backup is
replaced by another backup of the machine.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, NoReturn

import httpx
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.core.config import BACKUP_MODE_DIRECT, get_settings
from app.models import BackupRunStatus, ExternalBackupMode, ExternalBackupRun, ExternalDisk
from app.services import direct_backup, direct_contents, direct_disks, direct_restore, direct_retention, direct_verify, guest_restores, restore_plan
from app.services.direct_restore import DiskSource
from app.services.engines.base import BackupEngine, BackupModeNotAvailable, RestoreRequest, RunContext

logger = logging.getLogger(__name__)

# Journal lines, coded in run_log.PBO_MESSAGES.
CONTENTS = "Disk contents updated: {groups} VM/CT, {versions} version(s)."
CONTENTS_FAILED = "Warning: the contents of the disk could not be read: {reason}"
KEPT_MOUNTED = "The disk stays mounted on the Proxmox host, ready for another backup."


def _not_available() -> NoReturn:
    raise BackupModeNotAvailable(BACKUP_MODE_DIRECT)


class DirectEngine(BackupEngine):
    uses_pbs = False
    cleanup_last = True
    restores_from_disk = True

    # --- before a run -----------------------------------------------------------------
    def readiness(self, db: Session, disk: ExternalDisk) -> dict[str, Any]:
        from app.services.backup_readiness import direct_disk_readiness

        return direct_disk_readiness(db, disk)

    def assert_idle(self) -> None:
        """Runs are already exclusive; a foreign vzdump on this disk is refused
        by `start_checks`, which knows the disk."""

    def start_checks(
        self,
        db: Session,
        disk: ExternalDisk,
        *,
        source: str | None,
        group_filter: list[str] | None,
        verify_only: bool,
        repair: bool,
        confirm_lost: bool,
    ) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        from app.services.backup_readiness import direct_backup_checks

        if repair:
            _not_available()
        reasons, _warnings, estimate = direct_backup_checks(db, disk, group_filter, verify_only=verify_only)
        return reasons, estimate

    def restore_copies(self, db: Session, *, guest: str | None, disk_id: int | None) -> list[dict[str, Any]]:
        return direct_restore.copies(db, guest=guest, disk_id=disk_id)

    def restore_preview(self, db: Session, disk: ExternalDisk, request: RestoreRequest) -> dict[str, Any]:
        return restore_plan.examine(db, DiskSource(db, disk), request)

    def restore_checks(self, db: Session, disk: ExternalDisk, request: RestoreRequest) -> dict[str, Any]:
        from app.services.backup_readiness import direct_agent_reasons

        if reasons := direct_agent_reasons(db, disk) or direct_contents.busy_reasons(disk):
            return {"reasons": reasons}
        return restore_plan.examine(db, DiskSource(db, disk), request, final=True)

    def record_restore(self, db: Session, run: ExternalBackupRun, disk: ExternalDisk, request: RestoreRequest, checked: dict[str, Any]) -> None:
        guest_restores.record(db, run, DiskSource(db, disk), request, checked)

    def plan(self, disk: ExternalDisk, source: str | None) -> Any:
        from app.services.external_backups import ExternalBackupPlan

        name = str(disk.direct.storage_id).removeprefix("pbo-")
        return ExternalBackupPlan(
            target_path=f"/mnt/pbo/{name}",
            mode=ExternalBackupMode.DEDICATED,
            preserves_existing_data=True,
            source=get_settings().pve_node_name,
        )

    # --- steps of a run -----------------------------------------------------------------
    def open_run(self, db: Session, run: ExternalBackupRun, disk: ExternalDisk, log: Callable[..., Any]) -> RunContext:
        if disk.direct is None or not disk.direct.storage_id:
            _not_available()  # a run left by something else than this mode
        return RunContext(db, run, disk, log)

    def make_available(self, ctx: RunContext) -> None:
        direct_backup.make_available(ctx)

    def prepare_and_copy(self, ctx: RunContext) -> None:
        direct_backup.copy_all(ctx)

    def cleanup(self, ctx: RunContext) -> None:
        direct_retention.apply(ctx)
        self._read_quietly(ctx)

    def refresh_contents(self, ctx: RunContext) -> None:
        try:
            _read(ctx)
        except (HTTPException, RuntimeError, httpx.HTTPError) as exc:
            ctx.log(step="contents", message=CONTENTS_FAILED.format(reason=getattr(exc, "message", None) or type(exc).__name__))
            return
        items = (ctx.disk.contents_cache or {}).get("items") or []
        ctx.log(step="contents", message=CONTENTS.format(groups=len(items), versions=sum(item["versions"] for item in items)))

    def verify_copied(self, ctx: RunContext) -> None:
        direct_verify.verify_copied(ctx)

    def verify_disk(self, ctx: RunContext) -> str:
        return direct_verify.verify_disk(ctx)

    def repair(self, ctx: RunContext) -> NoReturn:
        _not_available()

    def restore(self, ctx: RunContext) -> str:
        return guest_restores.restore(ctx, DiskSource(ctx.db, ctx.disk))

    # --- end of a run -------------------------------------------------------------------
    def release(self, ctx: RunContext) -> None:
        """A mounted disk is the normal state of this mode: nothing to give back."""
        ctx.log(step="release", message=KEPT_MOUNTED)

    def eject_within_run(self, ctx: RunContext) -> None:
        direct_disks.eject_within_run(ctx.db, ctx.disk, ctx.run)

    def release_cancelled(self, ctx: RunContext) -> None:
        if ctx.disk.direct.mounted:
            self.release(ctx)

    def end_run(self, ctx: RunContext) -> None:
        """A run that failed or was cancelled may have copied machines before."""
        if ctx.run.status == BackupRunStatus.FAILED and not ctx.run.interrupted and ctx.disk.direct.mounted:
            self._read_quietly(ctx)

    def _read_quietly(self, ctx: RunContext) -> None:
        try:
            _read(ctx)
        except (HTTPException, RuntimeError, httpx.HTTPError) as exc:
            logger.info("Direct disk %s: contents not read by run %s (%s)", ctx.disk.id, ctx.run.id, type(exc).__name__)

    def failure_summary(self, run: ExternalBackupRun, text: str) -> str | None:
        return None

    # --- outside a run ------------------------------------------------------------------
    def eject(self, db: Session, disk_id: int) -> ExternalDisk:
        return direct_disks.eject(db, disk_id)

    def read_contents(self, db: Session, disk: ExternalDisk) -> None:
        if disk.direct is None or not disk.direct.mounted:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"code": "contents_not_mounted", "message": "The disk is not mounted."})
        try:
            direct_contents.read_contents(db, disk)
        except (RuntimeError, httpx.HTTPError) as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail={"code": "contents_unavailable", "message": "Proxmox could not list the backups of the disk."}
            ) from exc

    def disk_pulled(self, db: Session, disk: ExternalDisk) -> None:
        direct_disks.pulled(db, disk)

    async def watch(self, session_factory: Callable[[], Session]) -> None:
        await direct_disks.watch(session_factory)


def _read(ctx: RunContext) -> None:
    """The backups on the disk and the room left, read now."""
    direct_contents.read_contents(ctx.db, ctx.disk)
    direct_disks.refresh_usage(ctx.disk)
    ctx.db.commit()
