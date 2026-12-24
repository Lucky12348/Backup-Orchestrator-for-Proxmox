"""BACKUP_MODE=direct: the USB disk stays on the Proxmox host.

Everything about the disk is real (services/direct_disks.py): readiness, eject,
removal without eject, watch. Copying onto it is not written yet: every step of
a run answers `backup_mode_not_available`, before anything touches the disk.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, NoReturn

from sqlalchemy.orm import Session

from app.core.config import BACKUP_MODE_DIRECT
from app.models import ExternalBackupRun, ExternalDisk
from app.services import direct_disks
from app.services.engines.base import BackupEngine, BackupModeNotAvailable, RunContext


def _not_yet() -> NoReturn:
    raise BackupModeNotAvailable(BACKUP_MODE_DIRECT)


class DirectEngine(BackupEngine):
    uses_pbs = False
    backups_available = False

    # --- before a run -----------------------------------------------------------------
    def readiness(self, db: Session, disk: ExternalDisk) -> dict[str, Any]:
        from app.services.backup_readiness import direct_disk_readiness

        return direct_disk_readiness(db, disk)

    def assert_idle(self) -> None:
        """The backup side is the disk itself: its runs are already exclusive."""

    def start_checks(self, db: Session, disk: ExternalDisk, **_: Any) -> NoReturn:
        _not_yet()

    def plan(self, disk: ExternalDisk, source: str | None) -> NoReturn:
        _not_yet()

    # --- steps of a run -----------------------------------------------------------------
    def open_run(self, db: Session, run: ExternalBackupRun, disk: ExternalDisk, log: Callable[..., Any]) -> NoReturn:
        _not_yet()

    def make_available(self, ctx: RunContext) -> NoReturn:
        _not_yet()

    def prepare_and_copy(self, ctx: RunContext) -> NoReturn:
        _not_yet()

    def cleanup(self, ctx: RunContext) -> NoReturn:
        _not_yet()

    def refresh_contents(self, ctx: RunContext) -> NoReturn:
        _not_yet()

    def verify_copied(self, ctx: RunContext) -> NoReturn:
        _not_yet()

    def verify_disk(self, ctx: RunContext) -> NoReturn:
        _not_yet()

    def repair(self, ctx: RunContext) -> NoReturn:
        _not_yet()

    def release(self, ctx: RunContext) -> NoReturn:
        _not_yet()

    def eject_within_run(self, ctx: RunContext) -> NoReturn:
        _not_yet()

    def release_cancelled(self, ctx: RunContext) -> NoReturn:
        _not_yet()

    def end_run(self, ctx: RunContext) -> NoReturn:
        _not_yet()

    def failure_summary(self, run: ExternalBackupRun, text: str) -> str | None:
        return None

    # --- outside a run ------------------------------------------------------------------
    def eject(self, db: Session, disk_id: int) -> ExternalDisk:
        return direct_disks.eject(db, disk_id)

    def read_contents(self, db: Session, disk: ExternalDisk) -> NoReturn:
        _not_yet()

    def disk_pulled(self, db: Session, disk: ExternalDisk) -> None:
        direct_disks.pulled(db, disk)

    async def watch(self, session_factory: Callable[[], Session]) -> None:
        await direct_disks.watch(session_factory)
