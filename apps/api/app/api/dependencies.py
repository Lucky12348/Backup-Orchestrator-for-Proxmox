from typing import Annotated

from fastapi import Depends
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.services.engines import get_engine


DbSession = Annotated[Session, Depends(get_db)]

# Route that acts on a disk without a run: 409 `backup_mode_not_available` first
# when the backup mode of the installation has no engine yet.
EngineAvailable = Depends(get_engine)
