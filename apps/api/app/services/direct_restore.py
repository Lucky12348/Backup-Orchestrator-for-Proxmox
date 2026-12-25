"""BACKUP_MODE=direct: the backups that can be restored are files on the disks PBO
prepared (Phase 8.5). guest_restores.py does the work.

One that was never read back is read first, and a machine is only replaced by a
backup this very run has read back.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import DirectCopy, DirectDisk, ExternalDisk, GuestRestore
from app.services import direct_backup, direct_contents, direct_verify, vzdump
from app.services.direct_backup import CopyFailure
from app.services.direct_disks import DirectFailure
from app.services.disk_contents import guest_names
from app.services.engines.base import RunContext
from app.services.restore_plan import RestoreSource, iso, living_guests, reason

# Journal lines, coded in run_log.PBO_MESSAGES.
CHECKED = "Backup already read back and good: it is not read again."
BAD_COPY = "The backup of {guest} is damaged: nothing was restored."
UNKNOWN_COPY = "The backup of {guest} could not be read back: nothing was restored."
DISK_UNAVAILABLE = "The disk is no longer mounted on the Proxmox host: the restore stopped."


def copies(db: Session, *, guest: str | None = None, disk_id: int | None = None) -> list[dict[str, Any]]:
    """Every backup known on every disk, plugged in or not, newest first; also of
    the machines that no longer exist."""
    names, alive = guest_names(db), living_guests(db)
    found = []
    query = select(ExternalDisk).join(DirectDisk, DirectDisk.disk_id == ExternalDisk.id)
    for disk in db.scalars(query if disk_id is None else query.where(ExternalDisk.id == disk_id)):
        for item in _on_disk(db, disk):
            if guest not in (None, item["guest"]):
                continue
            found.append(
                {
                    **item,
                    "disk_id": disk.id,
                    "disk_name": disk.display_name,
                    "connected": bool(disk.connected) and disk.handoff_status != "ejected",
                    "mounted": disk.direct.mounted,
                    "restorable": True,
                    "name": item["name"] or names.get(item["guest"]),
                    "exists": item["guest"] in alive,
                }
            )
    return sorted(found, key=lambda item: item["at"] or "", reverse=True)


def _on_disk(db: Session, disk: ExternalDisk) -> list[dict[str, Any]]:
    own = [
        {
            "copy": copy.file_name,
            "guest": copy.guest,
            "name": copy.name,
            "at": iso(copy.started_at),
            "size_bytes": copy.size_bytes,
            "foreign": False,
            "verified": copy.verify_result if copy.verify_result != "unverified" else None,
            "verified_at": iso(copy.verified_at) if copy.verify_result == "ok" else None,
        }
        for copy in direct_contents.own_copies(db, disk)
    ]
    cache = disk.contents_cache if isinstance(disk.contents_cache, dict) else {}
    foreign = [{**item, "name": None, "foreign": True, "verified": None, "verified_at": None} for item in cache.get("foreign") or []]
    return own + foreign


class DiskSource(RestoreSource):
    def __init__(self, db: Session, disk: ExternalDisk) -> None:
        self.db, self.disk = db, disk

    def find(self, copy: str) -> dict[str, Any] | None:
        if vzdump.guest_of(copy) is None or self.disk.direct is None:
            return None
        return next((item for item in _on_disk(self.db, self.disk) if item["copy"] == copy), None)

    def origin(self, copy: str) -> dict[str, Any]:
        own = next((item for item in direct_contents.own_copies(self.db, self.disk) if item.file_name == copy), None)
        return {"disk_id": self.disk.id, "partuuid": self.disk.direct.partuuid, "copy_id": own.id if own else None}

    def open(self, client: Any, node: str, copy: str, answer: dict[str, Any]) -> str | None:
        row = self.disk.direct
        if not (row.mounted and row.storage_enabled):
            answer["needs_mount"] = True
            return None
        volume = f"{row.storage_id}:backup/{copy}"
        if volume not in {str(item.get("volid")) for item in client.list_backups(node, str(row.storage_id))}:
            answer["reasons"].append(reason("copy_missing", "This backup is not on the disk."))
            return None
        return volume

    def lost(self, ctx: RunContext, *, unknown: bool) -> CopyFailure | None:
        try:
            state = direct_backup.disk_state(ctx)  # pulled out: RunInterrupted
        except DirectFailure:
            there = unknown  # the agent restarts: a restore that runs does not need it
        else:
            there = state["mounted"] and (unknown or state["volume_found"])
        return None if there else CopyFailure("restore_disk_unavailable", DISK_UNAVAILABLE)

    def verify(self, ctx: RunContext, row: GuestRestore) -> None:
        """Never a damaged backup; and to replace a machine, a backup read back now."""
        copy = ctx.db.get(DirectCopy, row.copy_id) if row.copy_id else None
        known_good = copy is not None and copy.verify_result == "ok" and not ctx.disk.verify_recommended
        read_by_this_run = copy is not None and copy.verified_at is not None and copy.verified_at >= ctx.run.started_at
        if known_good and (read_by_this_run or not row.replace):
            ctx.log(step="verify", message=CHECKED)
            return
        subject = copy or row
        direct_verify.read_one(ctx, subject)
        row.verify_result, row.verify_code, row.verified_at = subject.verify_result, subject.verify_code, subject.verified_at
        row.percent = row.speed = row.written_bytes = None
        ctx.db.commit()
        ctx.failure = None  # said below, about this restore
        if subject.is_damaged:
            raise CopyFailure("restore_copy_damaged", BAD_COPY.format(guest=row.guest))
        if subject.verify_result != "ok":
            raise CopyFailure("restore_copy_unverified", UNKNOWN_COPY.format(guest=row.guest))
