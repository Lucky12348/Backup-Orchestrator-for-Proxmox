"""BACKUP_MODE=direct: which machines go on the disk, the room they need, and
what the disk holds.

The contents come from the Proxmox API (backups of the storage of the disk) and
are cached on the disk in the shape of the PBS mode (disk_contents.py): the disk
sheet, the Resources page and the coverage read them while it is unplugged.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import DirectCopy, ExternalDisk, VirtualMachine
from app.services import capacity, direct_disks, disk_contents, guest_volumes, vzdump
from app.services.external_copies import vm_group
from app.services.proxmox_client import ProxmoxClient

logger = logging.getLogger(__name__)

GIB = 1024**3


def epoch(value: datetime) -> int:
    return int(value.replace(tzinfo=timezone.utc).timestamp())


def guest_of(vm: VirtualMachine) -> str:
    return str(vm_group(vm))


def select_guests(db: Session, group_filter: list[str] | None = None) -> list[VirtualMachine]:
    """The same selection as in the PBS mode: every machine that is not ignored,
    or the ones of `group_filter`. Only those of the node that has the disk."""
    from app.services.asset_ignores import get_asset_ignore_map, is_vm_ignored
    from app.services.infrastructure import ensure_infrastructure_ignored

    node = get_settings().pve_node_name
    guests = [
        vm
        for vm in db.scalars(select(VirtualMachine).where(VirtualMachine.source == "proxmox", VirtualMachine.enabled.is_(True)))
        if (vm.external_id or "").isdigit() and vm.node_name in (None, "", node)
    ]
    if group_filter:
        wanted = {str(item).removeprefix("group:") for item in group_filter}
        guests = [vm for vm in guests if guest_of(vm) in wanted]
    else:
        ensure_infrastructure_ignored(db, guests)
        ignored = get_asset_ignore_map(db, guests)
        guests = [vm for vm in guests if not is_vm_ignored(vm, ignored)]
    return sorted(guests, key=lambda vm: int(vm.external_id or 0))


# --- room on the disk ---------------------------------------------------------------------


def last_sizes(db: Session, disk: ExternalDisk) -> dict[str, int]:
    """Size of the last copy of each machine: on this disk first, else on any."""
    best: dict[str, tuple[bool, str, int]] = {}
    for other in db.scalars(select(ExternalDisk).where(ExternalDisk.contents_cache.is_not(None))):
        for item in (other.contents_cache or {}).get("items") or []:
            if item.get("size_bytes"):
                candidate = (other.id == disk.id, str(item.get("newest") or ""), int(item["size_bytes"]))
                best[item["group"]] = max(best.get(item["group"], candidate), candidate)
    return {group: size for group, (_here, _newest, size) in best.items()}


def estimate(db: Session, disk: ExternalDisk, group_filter: list[str] | None = None, *, free: int | None = None) -> dict[str, Any]:
    """What the next backup needs: the last copy of each machine, else the size
    given to its disks, which is a maximum (`known` is then False). Same shape as
    `capacity.check_space`, plus the machines and what Proxmox leaves out."""
    client, node = ProxmoxClient(), get_settings().pve_node_name
    sizes = last_sizes(db, disk)
    machines = []
    for vm in select_guests(db, group_filter):
        guest = guest_of(vm)
        volumes = guest_volumes.of_guest(client, node, guest)
        last = sizes.get(guest)
        allocated = (volumes.allocated if volumes else None) or (vm.size_gb or 0) * GIB
        machines.append(
            {
                "group": guest,
                "name": vm.name,
                "bytes": allocated if last is None else last,
                "maximum": last is None,
                "excluded": volumes.excluded if volumes else [],
            }
        )
    if free is None:
        free = disk.filesystem_free_gb * GIB if disk.filesystem_free_gb is not None else int((disk.capacity_gb or 0) * GIB * capacity.FORMAT_OVERHEAD)
    needed = sum(machine["bytes"] for machine in machines)
    copied_before = sum(machine["bytes"] for machine in machines if not machine["maximum"])
    return {
        "needed_bytes": needed,
        "copied_before_bytes": copied_before,
        "free_bytes": free,
        "new_snapshots": len(machines),
        "new_groups": sum(1 for machine in machines if machine["maximum"]),
        "known": bool(machines) and not any(machine["maximum"] for machine in machines),
        "contents_known": True,
        # Refused on real copies only: a maximum is just a warning.
        "sufficient": copied_before <= free,
        "machines": machines,
    }


def start_reasons(db: Session, disk: ExternalDisk, group_filter: list[str] | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any] | None]:
    """(refusals, warnings, estimate) of a backup on a prepared disk."""
    from app.services import direct_backup

    def reason(code: str, message: str, **params: Any) -> dict[str, Any]:
        return {"code": code, "message": message, **params}

    storage_id = disk.direct.storage_id
    try:
        busy = direct_backup.tasks_using(storage_id) if storage_id else []
    except Exception as exc:  # noqa: BLE001 - silent or refusing: nothing could be copied
        logger.info("Proxmox tasks not read (%s)", type(exc).__name__)
        return [reason("pve_unreachable", "Proxmox does not answer.")], [], None
    free = None  # asked now when the disk is mounted, else the last known value
    try:
        usage = direct_disks.host_state(disk).get("usage")
        free = int(usage["free_bytes"]) if usage else None
    except direct_disks.DirectFailure:
        pass
    result = estimate(db, disk, group_filter, free=free)
    reasons, warnings = [], []
    if busy:
        reasons.append(reason("storage_busy", "A Proxmox backup is writing on this disk."))
    if not result["machines"]:
        reasons.append(reason("no_guest_to_copy", "There is no VM nor container to copy."))
    if short := capacity.space_reason({**result, "needed_bytes": result["copied_before_bytes"]}):
        reasons.append(short)
    elif result["needed_bytes"] > result["free_bytes"]:
        warnings.append(
            reason(
                "space_may_be_short",
                "The disk may be too small: a machine never copied counts for the whole size of its disks.",
                needed_gib=round(result["needed_bytes"] / GIB, 1),
                free_gib=round(result["free_bytes"] / GIB, 1),
            )
        )
    return reasons, warnings, result


# --- contents of the disk --------------------------------------------------------------------


def backup_time(item: dict[str, Any], copy: DirectCopy | None, zone: str) -> int | None:
    """When the backup was made (epoch). Proxmox computes `ctime` from the file
    name, written in the local time of the host: during the hour that exists
    twice, it may be one hour off. PBO knows when its own task ran."""
    when = item.get("ctime")
    if not isinstance(when, int):
        local = vzdump.file_time(_name(item))
        if local is None:
            return None
        when = int(local.replace(tzinfo=ZoneInfo(zone)).timestamp())
    if copy is not None and copy.upid and copy.finished_at:
        first, last = vzdump.started_at(copy.upid) - 5, epoch(copy.finished_at) + 5
        if not first <= when <= last:
            when = next((moved for moved in (when - 3600, when + 3600) if first <= moved <= last), when)
    return when


def _name(item: dict[str, Any]) -> str:
    return str(item.get("volid") or "").rsplit("/", 1)[-1]


def read_contents(db: Session, disk: ExternalDisk) -> None:
    """Lists the backups of the storage now. A file PBO did not write is listed
    too, marked `foreign`."""
    from app.services.settings_service import effective_settings

    storage_id = str(disk.direct.storage_id)
    items = ProxmoxClient().list_backups(get_settings().pve_node_name, storage_id)
    own = {copy.file_name: copy for copy in db.scalars(select(DirectCopy).where(DirectCopy.disk_id == disk.id, DirectCopy.status == "done"))}
    zone = effective_settings(db).timezone
    snapshots = []
    for item in items:
        guest = vzdump.guest_of(_name(item))
        copy = own.get(_name(item))
        when = backup_time(item, copy, zone)
        if guest is None or when is None or not item.get("size"):
            continue
        kind, vmid = guest.split("/", 1)
        snapshots.append({"backup-type": kind, "backup-id": vmid, "backup-time": when, "size": int(item["size"]), "foreign": copy is None})
    disk_contents.store_contents(db, disk, snapshots)
    record_backups(db)


def record_backups(db: Session) -> None:
    """There is no PBS here: the last backup of a machine is its newest copy on a
    disk. The coverage, the dashboard and the Resources page read that date."""
    db.flush()
    newest: dict[str, str] = {}
    for disk in db.scalars(select(ExternalDisk).where(ExternalDisk.contents_cache.is_not(None))):
        for item in (disk.contents_cache or {}).get("items") or []:
            newest[item["group"]] = max(newest.get(item["group"], ""), str(item["newest"]))
    for vm in db.scalars(select(VirtualMachine)):
        at = newest.get(vm_group(vm) or "")
        vm.last_backup_at = datetime.fromisoformat(at.removesuffix("Z")) if at else None


def after_mount(db: Session, disk: ExternalDisk) -> None:
    """The disk is mounted: remove what an interrupted copy left on it, then read
    its contents. Never raises: the mount itself succeeded."""
    from app.services import direct_backup

    try:
        direct_backup.clean_leftovers(db, disk)
        read_contents(db, disk)
        db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.info("Direct disk %s: contents not read after the mount (%s)", disk.id, type(exc).__name__)
