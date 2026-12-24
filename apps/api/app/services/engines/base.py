"""What a run needs from a backup mode (Phase 8.2).

`external_backups._execute_external_backup_run` owns what is common: order of
the steps, checkpoints (cancelled, disk pulled out), states, journal,
notifications, end of the run. The engine does the work of each step.

Rules for an engine:

* it writes its journal lines through `ctx.log` and never finishes the run;
* a failure is an exception (`AgentCommandError`, a coded `HTTPException`,
  `VerifyFailed`, `RuntimeError`): the common code turns it into a failed run;
* a method documented "never raises" logs its own error instead.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models import ExternalBackupRun, ExternalDisk

if TYPE_CHECKING:
    from app.services.external_backup_execution import ExternalBackupExecutionStep
    from app.services.external_backups import ExternalBackupPlan


class BackupModeNotAvailable(HTTPException):
    code = "backup_mode_not_available"

    def __init__(self, mode: str) -> None:
        self.message = f"Not available in the backup mode of this installation ({mode})."
        super().__init__(status_code=status.HTTP_409_CONFLICT, detail={"code": self.code, "message": self.message})


class VerifyFailed(RuntimeError):
    """The copy on the disk cannot be trusted: the run fails."""

    code = "verify_failed"


@dataclass
class RunContext:
    """One run, shared by its steps. An engine may extend it."""

    db: Session
    run: ExternalBackupRun
    disk: ExternalDisk
    log: Callable[..., Any]
    # Set by `make_available`: first part of the final message of a backup.
    available_message: str = ""
    # Set by `prepare_and_copy`; also read when a later step fails.
    prepare: ExternalBackupExecutionStep | None = None
    export: ExternalBackupExecutionStep | None = None
    # Where the copy is on the disk; None = nothing to clean up nor to verify.
    store: str | None = None
    # Something went wrong but the next steps still make sense (a machine that
    # failed among others): the run fails with it once they are over.
    failure: HTTPException | None = None


class BackupEngine(ABC):
    # What the common code and the routes ask about a mode, instead of its name.
    uses_pbs = True
    # The retention runs after the verification: it deletes nothing for a machine
    # whose new copy is not good. PBS prunes first and verifies what remains.
    cleanup_last = False

    # --- before a run -----------------------------------------------------------------
    @abstractmethod
    def readiness(self, db: Session, disk: ExternalDisk) -> dict[str, Any]:
        """Can a backup start on this disk, and if not, why (coded reasons)."""

    @abstractmethod
    def assert_idle(self) -> None:
        """Raises when the backup side already works on an external disk."""

    @abstractmethod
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
        """Reasons to refuse this run (none = go) and the estimated copy."""

    @abstractmethod
    def plan(self, disk: ExternalDisk, source: str | None) -> ExternalBackupPlan:
        """Source, target path and mode written on the new run."""

    # --- steps of a run, in order -------------------------------------------------------
    @abstractmethod
    def open_run(self, db: Session, run: ExternalBackupRun, disk: ExternalDisk, log: Callable[..., Any]) -> RunContext:
        """Context of the run; does nothing on the disk."""

    @abstractmethod
    def make_available(self, ctx: RunContext) -> None:
        """Puts the disk where the copy is written."""

    @abstractmethod
    def prepare_and_copy(self, ctx: RunContext) -> None:
        """Prepares or reuses the storage of the disk, then copies onto it."""

    @abstractmethod
    def cleanup(self, ctx: RunContext) -> None:
        """Applies the retention of the disk. A failure is only a warning."""

    @abstractmethod
    def refresh_contents(self, ctx: RunContext) -> None:
        """Reads what the disk holds now and caches it."""

    @abstractmethod
    def verify_copied(self, ctx: RunContext) -> None:
        """Verifies the versions this run copied."""

    @abstractmethod
    def verify_disk(self, ctx: RunContext) -> str:
        """Verification run: checks everything on the disk; its final message."""

    @abstractmethod
    def repair(self, ctx: RunContext) -> str:
        """Repair run: replaces the damaged versions; its final message."""

    # --- end of a run ---------------------------------------------------------------------
    @abstractmethod
    def release(self, ctx: RunContext) -> None:
        """Gives the disk back, connected and ready. Never raises."""

    @abstractmethod
    def eject_within_run(self, ctx: RunContext) -> None:
        """Ejects the disk as the last step of the run. Never raises."""

    @abstractmethod
    def release_cancelled(self, ctx: RunContext) -> None:
        """Gives the disk back after a cancellation, wherever the run stopped."""

    @abstractmethod
    def end_run(self, ctx: RunContext) -> None:
        """Last tidying of every run, whatever its result."""

    @abstractmethod
    def failure_summary(self, run: ExternalBackupRun, text: str) -> str | None:
        """Readable message for a known technical error, else None."""

    # --- outside a run --------------------------------------------------------------------
    @abstractmethod
    def eject(self, db: Session, disk_id: int) -> ExternalDisk:
        """Manual eject (its own run in the history)."""

    @abstractmethod
    def read_contents(self, db: Session, disk: ExternalDisk) -> None:
        """Reads the contents of a plugged disk now and caches them."""

    @abstractmethod
    def disk_pulled(self, db: Session, disk: ExternalDisk) -> None:
        """The disk was pulled out while in use, without an eject."""

    @abstractmethod
    async def watch(self, session_factory: Callable[[], Session]) -> None:
        """Background watch of the disks in use, from the start of the app."""
