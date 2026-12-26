from typing import Annotated

from fastapi import Depends
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import get_db
from app.services import update_gate
from app.services.engines import BackupModeNotAvailable, get_engine


DbSession = Annotated[Session, Depends(get_db)]


# Route that belongs to one backup mode: 409 `backup_mode_not_available` first in
# the other one, before anything is read or touched.
def _pbs_only() -> None:
    if not get_engine().uses_pbs:
        raise BackupModeNotAvailable(get_settings().backup_mode)


def _direct_only() -> None:
    if get_engine().uses_pbs:
        raise BackupModeNotAvailable(get_settings().backup_mode)


def _not_during_update(db: DbSession) -> None:
    update_gate.assert_open(db)


# Short work on a disk that leaves no run behind it.
NotDuringUpdate = Depends(_not_during_update)
PbsOnly = Depends(_pbs_only)
DirectOnly = Depends(_direct_only)
