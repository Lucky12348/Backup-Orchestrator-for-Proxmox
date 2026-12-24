"""BACKUP_MODE=direct: which backups leave the disk, and how.

PBO chooses, with the settings of the disk and the algorithm of Proxmox
(`prune_mark_backup_group`, PVE/Storage.pm in pve-storage), then deletes one exact
volume at a time through the API of Proxmox. `prunebackups` is never used: it
would also count and delete the backups added by hand.

A backup leaves only when ALL of this is true, read again just before:

* PBO made it, on this very volume, and knows its name and size;
* it is not protected in Proxmox, nor damaged (the operator decides then);
* the same machine was copied with success by THIS run, and that copy was found
  good if the verification was asked;
* that newer copy is really there, on the mounted disk.

A machine that failed, was skipped or no longer exists keeps everything.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import DirectCopy, ExternalDisk
from app.services import direct_contents, direct_disks, disk_profile
from app.services.direct_disks import DirectFailure
from app.services.engines.base import RunContext
from app.services.proxmox_client import ProxmoxClient

logger = logging.getLogger(__name__)

DELETE_PATIENCE = 600.0

# Journal lines, coded in run_log.PBO_MESSAGES.
APPLYING = "Applying the retention of the disk: {options}."
KEPT = "Kept {file}: rule {rule}."
DELETED = "Deleted {file}: no retention rule keeps it."
PROTECTED = "Kept {file}: protected in Proxmox."
UNTOUCHED = "Every backup of {guest} is kept: {why}."
WARNING = "Retention warning: {reason}"
RESULT = "Retention done: {removed} backup(s) deleted, {kept} kept."

RULES = {
    "keep-last": lambda at: at.timestamp(),
    "keep-hourly": lambda at: at.strftime("%H/%d/%m/%Y"),
    "keep-daily": lambda at: at.strftime("%d/%m/%Y"),
    "keep-weekly": lambda at: at.strftime("%V/%G"),
    "keep-monthly": lambda at: at.strftime("%m/%Y"),
    "keep-yearly": lambda at: at.strftime("%Y"),
}


@dataclass(frozen=True)
class Backup:
    copy: DirectCopy
    when: int  # epoch


def mark(times: list[int], options: dict[str, int], zone: str) -> list[str | None]:
    """The rule that keeps each backup of ONE machine, None = it leaves. Same
    result as Proxmox: newest first, rules in this order, a period already
    represented by a kept backup is not counted again, local time of the host."""
    kept: list[str | None] = [None] * len(times)
    if not any(options.get(rule) for rule in RULES):
        return ["keep-all"] * len(times)
    where = ZoneInfo(zone)
    order = sorted(range(len(times)), key=lambda index: times[index], reverse=True)
    removed: set[int] = set()
    for rule, period in RULES.items():
        count = options.get(rule) or 0
        if not count:
            continue
        name = {index: period(datetime.fromtimestamp(times[index], where)) for index in order}
        already = {name[index] for index in order if kept[index]}
        added: set[Any] = set()
        for index in order:
            if kept[index] or index in removed or name[index] in already:
                continue
            if name[index] in added:
                removed.add(index)
                continue
            if len(added) >= count:
                break
            added.add(name[index])
            kept[index] = rule
    return kept


def host_zone(db: Session) -> str:
    """Proxmox counts days and weeks in the time zone of its host."""
    from app.services.settings_service import effective_settings

    try:
        zone = str(ProxmoxClient().node_time(get_settings().pve_node_name).get("timezone") or "")
        ZoneInfo(zone)
        return zone
    except (RuntimeError, httpx.HTTPError, ZoneInfoNotFoundError, ValueError):
        return effective_settings(db).timezone


def backups_of(db: Session, disk: ExternalDisk, zone: str) -> dict[str, list[Backup]]:
    """The backups the rules count, by machine: made by PBO on this volume, still
    there, neither protected (like Proxmox) nor damaged."""
    found: dict[str, list[Backup]] = {}
    for copy in direct_contents.own_copies(db, disk):
        when = direct_contents.backup_time({"volid": copy.file_name}, copy, zone)
        if when is not None and not copy.protected and not copy.is_damaged:
            found.setdefault(copy.guest, []).append(Backup(copy, when))
    return found


def preview(db: Session, disk: ExternalDisk, retention: dict[str, Any]) -> dict[str, Any]:
    """What the next backup would delete with these settings, if every machine is
    copied with success. Nothing is asked to the disk."""
    options = disk_profile.prune_options(retention)
    zone = host_zone(db)
    now = int(time.time())
    known = backups_of(db, disk, zone)
    groups = []
    for guest in (direct_contents.guest_of(vm) for vm in direct_contents.select_guests(db)):
        times = [backup.when for backup in known.get(guest, [])]
        leaving = sum(1 for rule in mark([now, *times], options, zone)[1:] if rule is None)
        groups.append({"group": guest, "kept": len(times) - leaving, "deleted": leaving})
    return {"deleted": sum(item["deleted"] for item in groups), "groups": [item for item in groups if item["deleted"]]}


# --- in a run ----------------------------------------------------------------------------


def apply(ctx: RunContext) -> None:
    """Last step before the eject. Never fails the run: a warning says why."""
    try:
        _apply(ctx)
    except (DirectFailure, RuntimeError, httpx.HTTPError) as exc:
        from app.services.external_backups import RunInterrupted
        from app.services.run_control import RunCancelled

        if isinstance(exc, (RunInterrupted, RunCancelled)):
            raise
        logger.warning("Retention of disk %s stopped (%s)", ctx.disk.id, exc)
        _warn(ctx, getattr(exc, "message", None) or " ".join(str(exc).split())[:300] or type(exc).__name__)


def _warn(ctx: RunContext, reason: str) -> None:
    ctx.log(step="cleanup", message=WARNING.format(reason=reason))


def _apply(ctx: RunContext) -> None:
    from app.services import direct_backup

    db, run, disk = ctx.db, ctx.run, ctx.disk
    options = disk_profile.prune_options(disk_profile.retention_of(disk))
    ctx.log(step="cleanup", message=APPLYING.format(options=", ".join(f"{name}={value}" for name, value in options.items())))
    zone = host_zone(db)
    known = backups_of(db, disk, zone)
    removed = kept = 0
    for fresh in direct_backup.copies_of(db, run.id):
        direct_backup.checkpoint(ctx)
        why = _untouched(fresh, bool(run.verify_after_backup))
        if why:
            ctx.log(step="cleanup", message=UNTOUCHED.format(guest=fresh.guest, why=why))
            continue
        # A good backup is on the disk: the logs of earlier failures have no use.
        direct_backup.clean_logs(ctx, fresh)
        group = known.get(fresh.guest, [])
        fresh_at = next((item.when for item in group if item.copy.id == fresh.id), 0)
        for backup, rule in zip(group, mark([item.when for item in group], options, zone), strict=True):
            name = str(backup.copy.file_name)
            if rule is not None or backup.when >= fresh_at:
                kept += 1
                ctx.log(step="cleanup", message=KEPT.format(file=name, rule=rule or "keep-last"))
                continue
            direct_backup.checkpoint(ctx)
            problem = delete(db, disk, backup.copy, newer=fresh)
            if problem == "protected":
                ctx.log(step="cleanup", message=PROTECTED.format(file=name))
            elif problem:
                _warn(ctx, problem)
            else:
                removed += 1
                ctx.log(step="cleanup", message=DELETED.format(file=name))
    ctx.log(step="cleanup", message=RESULT.format(removed=removed, kept=kept))


def _untouched(fresh: DirectCopy, verified: bool) -> str | None:
    if fresh.status != "done":
        return "not copied by this backup"
    if fresh.is_damaged:
        return "its new copy is damaged"
    if verified and fresh.verify_result != "ok":
        return "its new copy was not verified"
    return None


# --- one backup --------------------------------------------------------------------------


def delete(db: Session, disk: ExternalDisk, copy: DirectCopy, *, newer: DirectCopy | None) -> str | None:
    """Deletes one backup, after a last look at the disk and at the file. None =
    deleted, "protected", or why it was not. `newer`: the copy of the same
    machine that must remain (retention); None when the operator asked."""
    db.refresh(disk.direct)
    storage_id, name = str(disk.direct.storage_id), str(copy.file_name)
    state = direct_disks.host_state(disk)
    if not (state["mounted"] and state["volume_found"] and state["storage_id"] == storage_id) or copy.partuuid != disk.direct.partuuid:
        raise DirectFailure("disk_not_mounted", "The disk is no longer the one that was mounted: nothing more is deleted.")
    client, node = ProxmoxClient(), get_settings().pve_node_name
    files = {str(item.get("volid") or ""): item for item in client.list_backups(node, storage_id)}

    def on_disk(one: DirectCopy) -> dict[str, Any] | None:
        item = files.get(f"{storage_id}:backup/{one.file_name}")
        return item if item and one.size_bytes and int(item.get("size") or 0) == one.size_bytes else None

    if newer is not None:
        if newer.id == copy.id or newer.guest != copy.guest or newer.status != "done" or newer.is_damaged:
            return f"{name} is kept: no newer good backup of this machine."
        if on_disk(newer) is None:
            return f"{name} is kept: the new backup is not on the disk any more."
    item = on_disk(copy)
    if item is None:
        return f"{name} is no longer the file PBO wrote: it is left alone."
    if item.get("protected"):
        copy.protected = True
        db.commit()
        return "protected"
    volume = f"{storage_id}:backup/{name}"
    try:
        _wait(client, node, client.delete_volume(node, storage_id, volume))
    except (RuntimeError, httpx.HTTPError) as exc:
        logger.warning("Backup %s not deleted (%s)", volume, exc)
        return f"{name} could not be deleted: {' '.join(str(exc).split())[:200] or type(exc).__name__}"
    copy.removed_at = datetime.utcnow()
    db.commit()
    try:
        direct_disks.clean_dump(disk, str(copy.upid), [f"{name}.sha256"])
    except DirectFailure as exc:  # a line about a file that is gone, nothing more
        logger.info("Checksum file of %s left on the disk (%s)", name, exc.code)
    return None


def _wait(client: ProxmoxClient, node: str, upid: Any) -> None:
    from app.services import direct_backup

    if not isinstance(upid, str) or not upid.startswith("UPID:"):
        return  # done at once
    deadline = time.monotonic() + DELETE_PATIENCE
    while time.monotonic() < deadline:
        try:
            task = client.task_status(node, upid)
        except (RuntimeError, httpx.HTTPError) as exc:
            if not direct_backup.is_silence(exc):
                raise
            task = {}
        if task.get("status") == "stopped":
            if not direct_backup.vzdump.is_success(task.get("exitstatus")):
                raise RuntimeError(str(task.get("exitstatus") or "the task failed"))
            return
        time.sleep(direct_backup.POLL_SECONDS)
    raise RuntimeError("Proxmox did not finish in time")
