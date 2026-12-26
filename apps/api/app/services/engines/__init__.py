"""Backup modes (Phase 8.2): who does the work of a run.

`BACKUP_MODE` is chosen in the first-run wizard (services/backup_mode.py) and never
changes once it is finished. Before the choice there is no engine at all:

* "pbs"    the USB disk is handed to the PBS VM, PBS copies its datastore onto
           it (`engines/pbs.py`). `PBS_MODE` (api | agent) is a detail of it;
* "direct" the disk stays on the Proxmox host (`engines/direct.py`): prepared,
           mounted and ejected there, the machines copied onto it by vzdump.

`get_engine()` is the ONLY place that chooses. Code common to both modes calls
the engine; it never tests the mode itself.
"""

from __future__ import annotations

from app.core.config import BACKUP_MODE_DIRECT, BACKUP_MODE_PBS, get_settings
from app.services.engines.base import BackupEngine, BackupModeNotAvailable, RestoreRequest, RunContext, VerifyFailed

__all__ = ["BackupEngine", "BackupModeNotAvailable", "RestoreRequest", "RunContext", "VerifyFailed", "get_engine"]


def get_engine() -> BackupEngine:
    """Engine of this installation. Raises before anything touches a disk."""
    mode = get_settings().backup_mode
    if mode == BACKUP_MODE_DIRECT:
        from app.services.engines.direct import DirectEngine

        return DirectEngine()
    if mode != BACKUP_MODE_PBS:
        raise BackupModeNotAvailable(mode)
    from app.services.engines.pbs import PbsEngine

    return PbsEngine()
