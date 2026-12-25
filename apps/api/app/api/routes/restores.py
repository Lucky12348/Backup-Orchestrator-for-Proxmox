"""Restoring a VM or a container (Phase 8.5). The same routes for every backup
mode: the engine does the work."""

from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, status
from pydantic import BaseModel, Field

from app.api.dependencies import DbSession
from app.models import ExternalDisk
from app.services.engines import RestoreRequest, get_engine

router = APIRouter(prefix="/restores", tags=["restores"])

CopyName = Annotated[str, Field(min_length=1, max_length=128)]
Vmid = Annotated[str, Field(pattern=r"^[1-9]\d{2,8}$")]
Storage = Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_.-]{0,99}$")]


class RestorePreviewRequest(BaseModel):
    # None: a mode whose backups are not on a disk (`restores_from_disk`).
    disk_id: int | None = Field(default=None, gt=0)
    # `copy` in the JSON: the name GET /restores/copies gives to the backup.
    copy_name: CopyName = Field(alias="copy")
    replace: bool = False
    vmid: Vmid | None = None
    storage: Storage | None = None


class RestoreStartRequest(RestorePreviewRequest):
    confirmation: bool = False
    # Replacing a machine: its exact name, and the snapshots that will be lost.
    confirm_name: str | None = Field(default=None, max_length=255)
    snapshots: list[Annotated[str, Field(max_length=64)]] = Field(default_factory=list, max_length=200)
    auto_eject_after_success: bool = False


@router.get("/copies")
def list_copies(
    db: DbSession,
    guest: Annotated[str | None, Query(pattern=r"^(vm|ct)/\d{1,9}$")] = None,
    disk_id: Annotated[int | None, Query(gt=0)] = None,
) -> list[dict[str, Any]]:
    """Every known backup, newest first: of one machine, of one disk, or all of
    them. Also on the disks that are not plugged in. `restorable`: from here."""
    return get_engine().restore_copies(db, guest=guest, disk_id=disk_id)


@router.post("/preview")
def preview_restore(payload: RestorePreviewRequest, db: DbSession) -> dict[str, Any]:
    """What would happen; changes nothing."""
    engine = get_engine()
    disk = db.get(ExternalDisk, payload.disk_id) if engine.restores_from_disk and payload.disk_id else None
    if disk is None and engine.restores_from_disk:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Disk not found")
    return engine.restore_preview(db, disk, _request(payload))


@router.post("")
def start_restore(payload: RestoreStartRequest, background_tasks: BackgroundTasks, db: DbSession) -> dict[str, Any]:
    from app.services.external_backups import execute_external_backup_run, run_external_backup

    request = _request(payload, name=payload.confirm_name, snapshots=tuple(payload.snapshots))
    run = run_external_backup(db, payload.disk_id, payload.confirmation, auto_eject_after_success=payload.auto_eject_after_success, restore=request)
    background_tasks.add_task(execute_external_backup_run, run.id)
    return {"run_id": run.id, "status": run.status.value}


def _request(payload: RestorePreviewRequest, **values: Any) -> RestoreRequest:
    return RestoreRequest(copy=payload.copy_name, replace=payload.replace, vmid=payload.vmid, storage=payload.storage, **values)
