"""Backup modes (Phase 8.2): who does the work of a run.

`BACKUP_MODE` is chosen at installation and never changes afterwards:

* "pbs"    the USB disk is handed to the PBS VM, PBS copies its datastore onto
           it (`engines/pbs.py`). `PBS_MODE` (api | agent) is a detail of it;
* "direct" the disk stays on the Proxmox host, vzdump writes on it. Not
           available yet: everything that would act on a disk answers 409
           `backup_mode_not_available`.

`get_engine()` is the ONLY place that chooses. Code common to both modes calls
the engine; it never tests the mode itself.
"""

from __future__ import annotations

from fastapi import HTTPException, status

from app.core.config import BACKUP_MODE_PBS, get_settings
from app.services.engines.base import BackupEngine, RunContext, VerifyFailed

__all__ = ["BackupEngine", "BackupModeNotAvailable", "RunContext", "VerifyFailed", "get_engine"]


class BackupModeNotAvailable(HTTPException):
    code = "backup_mode_not_available"

    def __init__(self, mode: str) -> None:
        self.message = f"The backup mode of this installation ({mode}) is not available in this version."
        super().__init__(status_code=status.HTTP_409_CONFLICT, detail={"code": self.code, "message": self.message})


def get_engine() -> BackupEngine:
    """Engine of this installation. Raises before anything touches a disk."""
    mode = get_settings().backup_mode
    if mode != BACKUP_MODE_PBS:
        raise BackupModeNotAvailable(mode)
    from app.services.engines.pbs import PbsEngine

    return PbsEngine()
