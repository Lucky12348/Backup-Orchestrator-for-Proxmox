"""BACKUP_MODE=pbs: the backups that can be restored are the snapshots of the main
PBS datastore, read by Proxmox through a storage of type `pbs` that the operator
already has (Phase 8.5.1). guest_restores.py does the work.

PBO finds that storage, never creates nor changes it, and never handles its
password. The external disks play no part: their copies are listed, with their
disk, but a restore from them is done by hand (docs/RESTORE.md).

Names (pve-storage, PVE/Storage/PBSPlugin.pm `print_volid`): the snapshot
"vm/100/2026-12-25T10:00:00Z" is the volume "<storage>:backup/vm/100/2026-…Z".
"""

from __future__ import annotations

import re
import socket
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import ExternalDisk, GuestRestore
from app.services.direct_backup import CopyFailure
from app.services.disk_contents import _iso, cached_keys, guest_names, snapshot_key
from app.services.engines.base import RunContext
from app.services.pbs_client import PBSClient, PBSTaskError
from app.services.restore_plan import RestoreSource, living_guests, reason, refuse_missing_rights

DEFAULT_PORT = 8007
_COPY = re.compile(r"^(?P<kind>vm|ct)/(?P<id>[1-9]\d{2,8})/(?P<at>\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ)$")
_STATES = {"ok": "ok", "failed": "damaged"}

# Journal lines, coded in run_log.PBO_MESSAGES.
VERIFIED = "Backup already verified by PBS: it is not verified again."
VERIFYING = "PBS verifies the backup of {guest} before anything is replaced: {file}"
BAD_COPY = "PBS found the backup of {guest} damaged: nothing was restored."
UNKNOWN_COPY = "PBS could not verify the backup of {guest}: nothing was restored."


def copies(db: Session, *, guest: str | None = None, disk_id: int | None = None) -> list[dict[str, Any]]:
    """The backups of the main datastore, and those of the external disks; newest
    first. `disk_id`: of this disk only, PBS is then not asked."""
    names, alive = guest_names(db), living_guests(db)
    found = [] if disk_id is not None else _in_datastore()
    disks = select(ExternalDisk).where(ExternalDisk.contents_cache.is_not(None))
    for disk in db.scalars(disks if disk_id is None else disks.where(ExternalDisk.id == disk_id)):
        found += _on_disk(disk)
    wanted = [item for item in found if guest in (None, item["guest"])]
    for item in wanted:
        item["name"], item["exists"] = names.get(item["guest"]), item["guest"] in alive
    return sorted(wanted, key=lambda item: item["at"], reverse=True)


def _in_datastore() -> list[dict[str, Any]]:
    try:
        return _snapshots()
    except (RuntimeError, httpx.HTTPError) as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail={"code": "pbs_unreachable", "message": "PBS does not answer, or refused to list its backups."}
        ) from exc


def _snapshots() -> list[dict[str, Any]]:
    settings = get_settings()
    found = []
    for item in PBSClient(settings).list_snapshots(settings.pbs_datastore):
        copy = _copy_name(snapshot_key(item))
        # No size: this backup is being written.
        if copy is None or not isinstance(item.get("size"), int):
            continue
        checked = item.get("verification") if isinstance(item.get("verification"), dict) else {}
        verified = _STATES.get(str(checked.get("state")))
        found.append(
            _item(copy, settings.pbs_datastore, size_bytes=item["size"], verified=verified, verified_at=_checked_at(checked) if verified == "ok" else None, restorable=True)
        )
    return found


def _on_disk(disk: ExternalDisk) -> list[dict[str, Any]]:
    damaged = {item.get("key") for item in disk.damaged_snapshots or []}
    return [
        _item(
            copy, disk.pbs_datastore_name, verified="damaged" if key in damaged else None, restorable=False,
            disk_id=disk.id, disk_name=disk.display_name, connected=bool(disk.connected) and disk.handoff_status != "ejected",
        )
        for key in cached_keys(disk) or ()
        if (copy := _copy_name(key))
    ]  # fmt: skip


def _item(copy: str, datastore: str | None, **values: Any) -> dict[str, Any]:
    guest, _, at = copy.rpartition("/")
    return {
        "copy": copy, "guest": guest, "at": at, "datastore": datastore, "size_bytes": None, "foreign": False, "verified": None,
        "verified_at": None, "disk_id": None, "disk_name": None, "connected": True, "mounted": False, "name": None, **values,
    }  # fmt: skip


def _copy_name(key: str | None) -> str | None:
    """"vm/100/1700000000" -> "vm/100/2023-11-14T22:13:20Z"; None for a host backup."""
    if key is None:
        return None
    group, _, epoch = key.rpartition("/")
    name = f"{group}/{_iso(int(epoch))}" if epoch.isdigit() else ""
    return name if _COPY.match(name) else None


def _checked_at(checked: dict[str, Any]) -> str | None:
    parts = str(checked.get("upid") or "").split(":")
    try:
        return _iso(int(parts[5], 16))  # UPID:node:pid:pstart:task_id:starttime:…
    except (IndexError, ValueError, OverflowError):
        return None


class PbsSource(RestoreSource):
    def find(self, copy: str) -> dict[str, Any] | None:
        return next((item for item in _snapshots() if item["copy"] == copy), None) if _COPY.match(copy) else None

    def origin(self, copy: str) -> dict[str, Any]:
        return {"disk_id": None}

    def open(self, client: Any, node: str, copy: str, answer: dict[str, Any]) -> str | None:
        settings, reasons = get_settings(), answer["reasons"]
        matching = {str(item.get("storage")): item for item in client.list_storages() if _is_same_datastore(item, settings)}
        if not matching:
            url = urlsplit(settings.pbs_api_url)
            reasons.append(
                reason(
                    "pbs_storage_missing",
                    "Proxmox has no storage for this PBS datastore.",
                    server=url.hostname or "",
                    port=url.port or DEFAULT_PORT,
                    datastore=settings.pbs_datastore,
                    fingerprint=settings.pbs_fingerprint or "",
                )
            )
            return None
        usable = [str(item["storage"]) for item in client.node_storages(node, "backup") if item.get("active") and str(item.get("storage")) in matching]
        if not usable:
            reasons.append(reason("pbs_storage_off", "The Proxmox storage of this PBS datastore is disabled or does not answer.", storage=", ".join(sorted(matching))))
            return None
        encrypted = False
        for storage in sorted(usable):
            if not refuse_missing_rights(client, answer, {f"/storage/{storage}": ["Datastore.Allocate"]}):
                return None
            volume = f"{storage}:backup/{copy}"
            listed = next((item for item in client.list_backups(node, storage) if item.get("volid") == volume), None)
            if listed is None:
                continue
            if not listed.get("encrypted") or _can_decrypt(client, node, volume, listed["encrypted"], matching[storage].get("encryption-key")):
                return volume
            encrypted = True
        if encrypted:
            reasons.append(reason("copy_encrypted", "This backup is encrypted and Proxmox does not have its key.", storage=", ".join(sorted(usable))))
        else:
            reasons.append(reason("copy_not_visible", "Proxmox does not see this backup through its PBS storage.", storage=", ".join(sorted(usable))))
        return None

    def verify(self, ctx: RunContext, row: GuestRestore) -> None:
        """Only to replace a machine: PBS itself says that the backup is good. A new
        machine takes nothing away, and PBS checks each chunk it reads."""
        if not row.replace:
            return
        run, client, settings = ctx.run, PBSClient(get_settings()), get_settings()
        if self._state(row) != "ok":
            if run.pbs_task_upid is None:  # else PBO was restarted: the same task
                ctx.log(step="verify", message=VERIFYING.format(guest=row.guest, file=row.file_name))
                kind, number, at = row.file_name.split("/")
                epoch = int(datetime.strptime(at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp())
                run.pbs_task_upid = client.verify(settings.pbs_datastore, backup_type=kind, backup_id=number, backup_time=epoch)
                ctx.db.commit()
            try:
                client.wait_for_task(
                    run.pbs_task_upid,
                    timeout_seconds=settings.pbs_task_timeout_seconds,
                    on_line=lambda line: ctx.log(step="verify", message=None, line=line),
                    cancellable=True,
                )
            except PBSTaskError:
                pass  # what PBS wrote on the backup is what counts
            state = self._state(row)
        else:
            ctx.log(step="verify", message=VERIFIED)
            state = "ok"
        run.progress_percent = None
        row.verify_result, row.verified_at = state or "unverified", datetime.utcnow()
        ctx.db.commit()
        if state == "damaged":
            raise CopyFailure("restore_copy_damaged", BAD_COPY.format(guest=row.guest))
        if state != "ok":
            raise CopyFailure("restore_copy_unverified", UNKNOWN_COPY.format(guest=row.guest))

    def _state(self, row: GuestRestore) -> str | None:
        found = self.find(row.file_name)
        return found["verified"] if found else None


# --- the Proxmox storage --------------------------------------------------------------------------


def _is_same_datastore(item: dict[str, Any], settings: Any) -> bool:
    """Same datastore, no namespace (PBO uses the root one), same server: the same
    certificate, or the same address when one of them is not known."""
    if item.get("type") != "pbs" or item.get("datastore") != settings.pbs_datastore or item.get("namespace"):
        return False
    theirs, ours = _fingerprint(item.get("fingerprint")), _fingerprint(settings.pbs_fingerprint)
    if theirs and ours:
        return theirs == ours
    url = urlsplit(settings.pbs_api_url)
    if int(item.get("port") or DEFAULT_PORT) != (url.port or DEFAULT_PORT):
        return False
    return _same_host(str(item.get("server") or ""), url.hostname or "")


def _fingerprint(value: Any) -> str:
    return str(value or "").replace(":", "").strip().casefold()


def _same_host(one: str, other: str) -> bool:
    one, other = one.strip("[]").casefold(), other.strip("[]").casefold()
    return bool(one and other) and (one == other or bool(_addresses(one) & _addresses(other)))


def _addresses(host: str) -> set[str]:
    try:
        return {str(info[4][0]) for info in socket.getaddrinfo(host, None)}
    except OSError:
        return set()


def _can_decrypt(client: Any, node: str, volume: str, wanted: Any, key: Any) -> bool:
    """Proxmox gives fingerprints, or 1 when it has none. Reading the configuration
    of the machine, inside the backup, is the proof."""
    if not key:
        return False
    wanted, key = _fingerprint(wanted), _fingerprint(key)
    if "1" not in (wanted, key) and wanted != key:
        return False
    try:
        return bool(client.backup_config(node, volume))
    except RuntimeError:
        return False
