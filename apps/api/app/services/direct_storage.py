"""BACKUP_MODE=direct: the Proxmox storage of each disk (type `dir`).

`pbo-<id>` on `/mnt/pbo/<id>`, for backups only and on this node only. Proxmox
must never write there while the disk is absent, or it would fill the system
disk. Three independent guards:

* `is_mountpoint=yes`: the storage is offline unless something is mounted there;
* `create-base-path=0`, `create-subdirs=0`: Proxmox never creates the folder
  (the agent creates `dump` on the disk itself);
* `disable=1` whenever PBO has not mounted the disk.

PBO only touches a storage it created: its id is recorded (`storage_id`) before
the creation, and its type and path must still be ours. Any other storage with
that name is a coded conflict, left as it is.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import DirectDisk
from app.services.proxmox_client import ProxmoxClient


class StorageError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _call(action: Callable[[], Any]) -> Any:
    try:
        return action()
    except Exception as exc:  # noqa: BLE001 - Proxmox refused or did not answer: same consequence
        raise StorageError("storage_failed", f"Proxmox could not update its storage: {exc}") from None


def _existing(client: ProxmoxClient, storage_id: str) -> dict[str, Any] | None:
    return next((item for item in _call(client.list_storages) if item.get("storage") == storage_id), None)


def _is_ours(row: DirectDisk, storage_id: str, path: str, existing: dict[str, Any]) -> bool:
    return row.storage_id == storage_id and existing.get("type") == "dir" and existing.get("path") == path


def enable(db: Session, row: DirectDisk, *, storage_id: str, path: str) -> None:
    """Creates the storage, or puts ours back in service. The disk is mounted."""
    client = ProxmoxClient()
    node = get_settings().pve_node_name
    if not node:
        raise StorageError("storage_failed", "The name of the Proxmox node is not set.")
    options = {
        "content": "backup",
        "nodes": node,
        "is_mountpoint": "yes",
        "create-base-path": 0,
        "create-subdirs": 0,
        "disable": 0,
    }
    existing = _existing(client, storage_id)
    if existing is None:
        row.storage_id = storage_id
        db.commit()
        _call(lambda: client.create_storage({"storage": storage_id, "type": "dir", "path": path, **options}))
    elif _is_ours(row, storage_id, path, existing):
        _call(lambda: client.update_storage(storage_id, options))
    else:
        raise StorageError("storage_conflict", f"A Proxmox storage named {storage_id} already exists and was not created by PBO: it is left as it is.")
    row.storage_enabled = True
    row.storage_error = None
    db.commit()


def disable(db: Session, row: DirectDisk, *, path: str) -> None:
    """Out of service while the disk is not mounted. Nothing to do when the
    storage was deleted or replaced in Proxmox."""
    storage_id = row.storage_id
    if not storage_id:
        return
    client = ProxmoxClient()
    existing = _existing(client, storage_id)
    if existing is not None and _is_ours(row, storage_id, path, existing):
        _call(lambda: client.update_storage(storage_id, {"disable": 1}))
    row.storage_enabled = False
    db.commit()
