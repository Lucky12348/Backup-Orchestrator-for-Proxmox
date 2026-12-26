"""Putting one VM or container back in Proxmox (Phase 8.5), in both backup modes.

One Proxmox task, started with the token of PBO (`POST /nodes/{node}/qemu` or
`/lxc`), from a backup of a Proxmox storage. restore_plan.py says what is refused
and what a mode brings (`RestoreSource`: direct_restore.py, pbs_restore.py); this
module does the work and tidies up.

Rules:

* a damaged backup is never restored, and a machine is only replaced by a backup
  known to be good;
* everything is examined again just before the request;
* `launching_at` is committed before the request, the UPID right after: a restart
  of PBO follows the same task and never starts a second one;
* the machine is never started, a lock is never removed;
* what a failed restore to a NEW number leaves is removed when it is certainly
  ours (`_is_ours`), one exact volume after the other, then the configuration.
  Released versions of Proxmox leave it there: qemu-server PVE/API2/Qemu.pm
  `create_vm`, up to 9.2.15 and in 8.4, only removes the lock. In doubt nothing
  is touched. `--destroy-unreferenced-disks` is never used nor shown: it also
  deletes older disks of this number, on every storage;
* once the request may have reached Proxmox, every way out of `restore` closes the
  row, then tidies up, once. The watch takes over a row still open although its
  run is over (`settle_leftovers`).
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any, NoReturn

import httpx
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import DirectCopy, ExternalBackupRun, GuestRestore
from app.services import direct_backup, direct_contents, restore_plan, run_control, vzdump
from app.services.direct_backup import CopyFailure, ProxmoxGone
from app.services.engines.base import RestoreRequest, RunContext
from app.services.restore_plan import RestoreSource

logger = logging.getLogger(__name__)

TASK_TYPES = {"qemu": "qmrestore", "lxc": "vzrestore"}
# Any task that may have made or changed the machine of this number since.
_MAKERS = frozenset({"qmrestore", "vzrestore", "qmcreate", "vzcreate", "qmclone", "vzclone", "qmigrate", "vzmigrate"})
# The configuration Proxmox reserves a number with, once its `create` lock is
# gone: empty (pve-guest-common PVE/AbstractConfig.pm `create_and_lock_config`),
# then this (qemu-server PVE/QemuServer.pm `restore_vma_archive`,
# `restore_proxmox_backup_archive`). Nothing else is taken for a leftover.
_RESERVATIONS: tuple[dict[str, str], ...] = ({}, {"memory": "128"})
# A volume may stay busy for a moment. After that, the commands are enough.
RETRY_FOR = timedelta(hours=1)
_OPEN = frozenset({"waiting", "running"})

# Journal lines, coded in run_log.PBO_MESSAGES.
TO_NEW = "Restoring {guest} to the number {vmid}: {file}"
TO_REPLACE = "Restoring {guest} over the existing machine, whose current content is replaced: {file}"
NOT_RESTORED = "Warning: {volume} of {guest} is not restored ({reason}): {path}"
TASK_STARTED = "Proxmox restore task started: {upid}"
FOLLOWED = "The restore was started before PBO stopped: PBO follows it again."
DONE = "{target} is restored, in {seconds} s. It is not started."
REFUSED = "The restore was not started ({code}): {reason}"
FAILED = "The restore of {guest} failed: {reason}"
UNREACHABLE = "Proxmox does not answer any more: PBO stopped following the restore."
HOST_RESTARTED = "The Proxmox host restarted during the restore of {guest}."
# What is left after a failure, a cancellation or a removal of the disk.
OUTCOMES = {
    "removed": "Nothing is left of the unfinished machine {target}.",
    "left": "The unfinished machine {target} is still in Proxmox. On the Proxmox host, run: {command}",
    "unsure": "Something is left under the number {target}, and PBO cannot be sure it comes from this restore: look at it in Proxmox.",
    "intact": "{target} was not changed.",
    "locked": "{target} was not changed, but Proxmox left it locked. On the Proxmox host, run: {command}",
    "lost": "{target} is no longer usable: its former content was already removed. Restore it again from the same backup.",
}
FINISH_COMMAND = "To tidy up {target}, on the Proxmox host, run: {command}"
TRY_AGAIN = "PBO tries again by itself to remove what is left of {target}."
OUTCOME_UNKNOWN = "PBO cannot say yet what is left of {target}: it looks again as soon as Proxmox answers."

# `vma extract`, then `pbs-restore`, which starts again at 0 for each disk.
_PROGRESS = re.compile(r"^progress (?P<percent>\d{1,3})% \(read (?P<read>\d+) bytes(?P<disk>, zeroes = [^,]*)?, duration (?P<seconds>\d+) sec\)")
_USEFUL = re.compile(
    r"^(?:recovering backed-up configuration|restoring '|extracting archive|merging backed-up|Total bytes read|total bytes read"
    r"|space reduction|restore image complete|new volume ID is|restore-|rescan|skipping custom lxc|Detected container|WARN|warning|unable to|error)",
    re.IGNORECASE,
)


def row_of(db: Session, run_id: int) -> GuestRestore | None:
    return db.scalar(select(GuestRestore).where(GuestRestore.run_id == run_id).limit(1))


def _kind(row: GuestRestore) -> str:
    return "qemu" if row.is_vm else "lxc"


# --- before the run ----------------------------------------------------------------------------


def record(db: Session, run: ExternalBackupRun, source: RestoreSource, request: RestoreRequest, plan: dict[str, Any]) -> None:
    """In the transaction that creates the run; `plan` is the examination."""
    db.add(
        GuestRestore(
            run_id=run.id,
            **source.origin(request.copy),
            file_name=request.copy,
            guest=plan["guest"],
            name=plan["name"],
            vmid=plan["vmid"],
            replace=request.replace,
            storage=request.storage,
            confirm_name=request.name,
            snapshots=list(request.snapshots),
            unique=plan["unique"],
            size_bytes=plan["size_bytes"],
            status="waiting",
            log_line=0,
            clean_pending=False,
        )
    )
    run.current_group = plan["guest"]


def _request(row: GuestRestore) -> RestoreRequest:
    return RestoreRequest(
        copy=row.file_name, replace=row.replace, vmid=row.vmid, storage=row.storage, name=row.confirm_name, snapshots=tuple(row.snapshots or [])
    )


# --- the run --------------------------------------------------------------------------------------


def restore(ctx: RunContext, source: RestoreSource) -> str:
    """The step of the run; its final message. PBO restarted: goes on."""
    from app.services.external_backups import RunInterrupted

    row = row_of(ctx.db, ctx.run.id)
    if row is None:
        raise CopyFailure("restore_failed", FAILED.format(guest="-", reason="the request is lost"))
    if row.status == "done":
        return _done_message(row)
    if row.finished_at is not None:
        _finish_tidying(ctx, row)
    try:
        if row.launching_at is not None and row.upid is None:
            row.upid = _find_task(ctx.db, row)
            ctx.db.commit()
        if row.upid is not None:
            ctx.log(step="restore", message=FOLLOWED)
        else:
            _examine_again(ctx, row, source)  # before a reading that may last hours
            source.verify(ctx, row)
            _launch(ctx, row, source)
        exitstatus, errors = _follow(ctx, row, source)
        direct_backup.checkpoint(ctx)  # cancelled, or pulled out, while the task was ending
        if not vzdump.is_success(exitstatus):
            _failed(ctx, row, source, errors, exitstatus)
    except (RunInterrupted, run_control.RunCancelled, CopyFailure) as exc:
        _stop(ctx, row, exc)
        raise
    except ProxmoxGone:
        _give_up(ctx, row, "unreachable", UNREACHABLE)
        raise CopyFailure("restore_proxmox_unreachable", UNREACHABLE) from None
    except Exception as exc:  # noqa: BLE001 - whatever it is, the watch looks at what is left
        reason = " ".join(str(exc).split())[: vzdump.MAX_LINE]
        _give_up(ctx, row, "restore_failed", reason)
        raise CopyFailure("restore_failed", FAILED.format(guest=row.guest, reason=reason)) from None
    return _succeeded(ctx, row)


def _finish_tidying(ctx: RunContext, row: GuestRestore) -> NoReturn:
    """PBO stopped after the task had ended badly, while it was tidying up."""
    if row.upid is not None:
        try:
            task = direct_backup._client().task_status(direct_backup._node(), row.upid)
        except (RuntimeError, httpx.HTTPError):
            task = {}
        _tidy_up(ctx, row, finished_well=vzdump.is_success(str(task.get("exitstatus") or "")))
    if row.status == "cancelled":
        run_control.request(ctx.run.id)
        raise run_control.RunCancelled()
    if row.outcome == "lost":
        raise CopyFailure("restore_machine_lost", OUTCOMES["lost"].format(target=row.target))
    raise CopyFailure("restore_failed", FAILED.format(guest=row.guest, reason=row.reason or "PBO stopped"))


def _examine_again(ctx: RunContext, row: GuestRestore, source: RestoreSource) -> dict[str, Any]:
    if lost := source.lost(ctx, unknown=False):
        raise lost
    plan = restore_plan.examine(ctx.db, source, _request(row), final=True)
    if plan["reasons"]:
        reason = plan["reasons"][0]
        # The run window translates the code: only the values go with it.
        row.code, row.reason = reason["code"], reason.get("volumes") or reason.get("command")
        raise CopyFailure("restore_refused", REFUSED.format(code=reason["code"], reason=_with_command(reason)))
    return plan


def _launch(ctx: RunContext, row: GuestRestore, source: RestoreSource) -> None:
    db, client, node = ctx.db, direct_backup._client(), direct_backup._node()
    direct_backup.checkpoint(ctx)
    plan = _examine_again(ctx, row, source)  # nothing was destroyed yet: the last look
    volume = plan["archive"]
    saved = restore_plan.read_saved(client.backup_config(node, volume), row.is_vm)
    row.unique, row.name = plan["unique"], plan["name"]
    row.before = _photograph(client, node, row, [target["id"] for target in plan["targets"]]) | {"archive": volume, "bytes": sum(saved.created.values())}
    params = restore_plan.restore_params(saved, volume, row.vmid, row.storage, replace=row.replace, unique=row.unique)
    ctx.log(step="restore", message=(TO_REPLACE if row.replace else TO_NEW).format(guest=row.guest, vmid=row.vmid, file=row.file_name))
    for item in plan["not_restored"]:
        ctx.log(step="restore", message=NOT_RESTORED.format(guest=row.guest, **item))
    direct_backup.checkpoint(ctx)
    row.status, row.started_at = "running", datetime.utcnow()
    row.launching_at = row.started_at
    _progress(ctx, row)  # committed before the request: see `_find_task`
    try:
        upid = client.restore_guest(node, _kind(row), params)
    except Exception as exc:  # noqa: BLE001 - sorted: no answer, or a refusal
        if not direct_backup.is_silence(exc):
            row.launching_at = None
            reason = " ".join(str(exc).split())[: vzdump.MAX_LINE]
            row.code, row.reason = "launch_failed", reason
            raise CopyFailure("restore_failed", FAILED.format(guest=row.guest, reason=reason)) from None
        upid = _find_task(db, row)  # the request may have reached Proxmox
    if not vzdump.parse_upid(upid):
        raise CopyFailure("restore_failed", FAILED.format(guest=row.guest, reason="Proxmox did not start the task"))
    row.upid = upid
    db.commit()
    ctx.log(step="restore", message=TASK_STARTED.format(upid=upid))


def _with_command(reason: dict[str, Any]) -> str:
    detail = reason.get("volumes") or reason.get("command")
    return f"{reason['message']} {detail}" if detail else str(reason["message"])


def _find_task(db: Session, row: GuestRestore) -> str | None:
    known = set(db.scalars(select(GuestRestore.upid).where(GuestRestore.upid.is_not(None))))
    return direct_backup.find_task(TASK_TYPES[_kind(row)], row.vmid, row.launching_at, known)


def _progress(ctx: RunContext, row: GuestRestore) -> None:
    run, now = ctx.run, datetime.utcnow()
    run.current_group, run.current_speed = row.target, row.speed
    run.progress_percent = row.percent
    run.downloaded_bytes = row.written_bytes
    run.last_progress_at = now
    run.elapsed_seconds = max(0, int((now - run.started_at).total_seconds()))
    ctx.db.commit()


def _follow(ctx: RunContext, row: GuestRestore, source: RestoreSource) -> tuple[str, list[str]]:
    """Until the task ends: its exit status and its errors."""
    client, node, upid = direct_backup._client(), direct_backup._node(), str(row.upid)
    errors: list[str] = []
    seen, checked, disks = 0, float("-inf"), _Disks(int((row.before or {}).get("bytes") or 0))

    def ask(action: Callable[[], Any]) -> Any:
        return direct_backup._ask(action, lambda: direct_backup.checkpoint(ctx))

    while True:
        try:
            task = ask(lambda: client.task_status(node, upid))
        except RuntimeError as exc:
            if direct_backup._http_code(exc) is None:
                raise  # RunInterrupted
            return "unknown task", errors
        while True:  # after the status: once the task stopped, its log is complete
            lines = _log_lines(ask, client, node, upid, seen)
            for number, text in lines:
                seen = number
                _read_line(ctx, row, text, errors, disks, fresh=number > row.log_line)
            if len(lines) < vzdump.LOG_CHUNK:
                break
        row.log_line = max(row.log_line, seen)
        if task.get("status") == "stopped":
            ctx.db.commit()
            return str(task.get("exitstatus") or ""), errors
        if time.monotonic() - checked >= direct_backup.DISK_CHECK_SECONDS:
            checked = time.monotonic()
            if lost := source.lost(ctx, unknown=True):  # pulled out: RunInterrupted
                raise lost
        _progress(ctx, row)
        direct_backup.checkpoint(ctx)
        time.sleep(direct_backup.POLL_SECONDS)


def _log_lines(ask: Callable[..., Any], client: Any, node: str, upid: str, seen: int) -> list[tuple[int, str]]:
    try:
        lines = ask(lambda: client.task_log(node, upid, seen, vzdump.LOG_CHUNK))
    except RuntimeError as exc:
        if direct_backup._http_code(exc) is None:
            raise  # RunInterrupted
        return []
    return [(int(line["n"]), str(line.get("t") or "")) for line in lines if int(line.get("n") or 0) > seen and line.get("t") != "no content"]


class _Disks:
    """One progress for the machine, although PBS restores a disk after the other."""

    def __init__(self, total: int) -> None:
        self.total, self.before, self.current = total, 0, 0

    def read(self, count: int) -> tuple[int, float | None]:
        if count < self.current:
            self.before += self.current
        self.current = count
        done = self.before + count
        return done, min(100.0, round(done * 100 / self.total, 1)) if self.total else None


def _read_line(ctx: RunContext, row: GuestRestore, text: str, errors: list[str], disks: _Disks, *, fresh: bool) -> None:
    text = " ".join(text.split())[: vzdump.MAX_LINE]
    if match := _PROGRESS.match(text):
        row.percent, row.written_bytes = min(100.0, float(match["percent"])), int(match["read"])
        if match["disk"]:
            row.written_bytes, percent = disks.read(int(match["read"]))
            row.percent = row.percent if percent is None else percent
        if int(match["seconds"]):
            row.speed = f"{int(match['read']) / int(match['seconds']) / 1024**2:.1f} MiB/s"
        return
    failed = text.startswith("TASK ERROR: ")
    if failed:
        errors.append(text.removeprefix("TASK ERROR: "))
    if fresh and (failed or _USEFUL.match(text)):
        level = "ERROR" if failed else "WARN" if text.casefold().startswith(("warn", "unable", "error")) else "INFO"
        ctx.log(step="vzdump", message=f"{level}: {text}", **({"stream": "stderr"} if failed else {}))


# --- the end ------------------------------------------------------------------------------------------


def _seconds(row: GuestRestore) -> int:
    return max(0, int(((row.finished_at or datetime.utcnow()) - (row.started_at or datetime.utcnow())).total_seconds()))


def _done_message(row: GuestRestore) -> str:
    return DONE.format(target=row.target, seconds=_seconds(row))


def _succeeded(ctx: RunContext, row: GuestRestore) -> str:
    row.volumes = _new_names(row)
    row.percent = 100.0 if row.is_vm else None
    _close(ctx, row, "done", None, None)
    from app.services.proxmox_sync import sync_proxmox_inventory

    try:
        sync_proxmox_inventory(ctx.db)
    except Exception as exc:  # noqa: BLE001 - read again by the next synchronisation
        ctx.db.rollback()
        logger.info("Inventory not read after restore %s (%s)", row.id, type(exc).__name__)
    return _done_message(row)


def _new_names(row: GuestRestore) -> dict[str, list[str]] | None:
    """What each volume of the backup became (restore_plan._former_volumes)."""
    client, node = direct_backup._client(), direct_backup._node()
    try:
        saved = restore_plan.read_saved(client.backup_config(node, (row.before or {})["archive"]), row.is_vm)
        now = restore_plan.slots(client.guest_config(node, _kind(row), row.vmid), row.is_vm)
    except Exception as exc:  # noqa: BLE001 - later, an older backup is then only restored to a new number
        logger.info("Volumes of restore %s not read (%s)", row.id, type(exc).__name__)
        return None
    return {slot: [volume, now[slot]] for slot, volume in saved.volumes.items() if slot in now}


def _close(ctx: RunContext, row: GuestRestore, status: str, code: str | None, reason: str | None) -> None:
    row.status, row.finished_at, row.speed = status, datetime.utcnow(), None
    row.code, row.reason = code or row.code, (reason or row.reason or "")[:1000] or None
    if status == "done":
        row.code = row.reason = None
    _progress(ctx, row)


def _give_up(ctx: RunContext, row: GuestRestore, code: str, reason: str) -> None:
    """PBO cannot follow the task any more: the watch stops it, then tidies up."""
    if row.status in _OPEN:
        row.clean_pending = row.launching_at is not None
        _close(ctx, row, "failed", code, reason)


def _conclude(ctx: RunContext, row: GuestRestore, status: str, code: str | None, reason: str | None, *, finished_well: bool = False) -> None:
    """The task is over. Whatever stops PBO in between, the watch goes on."""
    row.clean_pending = True
    _close(ctx, row, status, code, reason)
    _tidy_up(ctx, row, finished_well=finished_well)


def _failed(ctx: RunContext, row: GuestRestore, source: RestoreSource, errors: list[str], exitstatus: str) -> None:
    reason = "; ".join(errors[:2]) or exitstatus or "unknown reason"
    restarted = direct_backup._host_restarted(row)
    # Unmounted by someone: said first. Pulled out: RunInterrupted, see `_stop`.
    if not restarted and (lost := source.lost(ctx, unknown=True)):
        _conclude(ctx, row, "failed", "disk_unavailable", reason)
        raise lost
    _conclude(ctx, row, "failed", vzdump.cause(reason).replace("copy_failed", "restore_failed"), reason)
    if row.outcome == "lost":
        raise CopyFailure("restore_machine_lost", OUTCOMES["lost"].format(target=row.target))
    if restarted:
        raise CopyFailure("restore_host_restarted", HOST_RESTARTED.format(guest=row.guest))
    raise CopyFailure("restore_failed", FAILED.format(guest=row.guest, reason=reason))


def _stop(ctx: RunContext, row: GuestRestore, why: Exception) -> None:
    """The run ends while the task runs or has just ended, or before it started."""
    status = "failed" if isinstance(why, CopyFailure) else "cancelled" if isinstance(why, run_control.RunCancelled) else "interrupted"
    if row.status not in _OPEN:
        return  # `_failed` said it all
    if row.upid is None:
        _close(ctx, row, status, None, None)
        return
    exitstatus = direct_backup._stop_task(row)
    if exitstatus is None:
        row.clean_pending = True
        _close(ctx, row, status, None, None)
        _say(ctx, OUTCOME_UNKNOWN.format(target=row.target))
        return
    finished_well = vzdump.is_success(exitstatus)
    if finished_well and row.replace:
        # It ended by itself just before: the machine is the one of the backup.
        row.volumes = _new_names(row)
        _close(ctx, row, "done", None, None)
        _say(ctx, _done_message(row))
        return
    _conclude(ctx, row, status, None, None, finished_well=finished_well)


# --- what is left -----------------------------------------------------------------------------------------


def _photograph(client: Any, node: str, row: GuestRestore, targets: list[str]) -> dict[str, Any]:
    """What exists under this number before the task: the only way to tell, after
    it, what this restore made."""
    slots: dict[str, str] = {}
    if row.replace:
        slots = restore_plan.slots(client.guest_config(node, _kind(row), row.vmid), row.is_vm)
    storages = sorted({*targets, *(volume.partition(":")[0] for volume in slots.values() if not volume.startswith("/"))})
    volumes = [volume for storage in storages for volume in client.guest_volumes(node, storage, row.vmid)]
    free = not row.replace and client.is_vmid_free(row.vmid)
    return {"free": free, "storages": storages, "slots": slots, "volumes": volumes}


def _say(ctx: RunContext, message: str) -> None:
    # An interrupted run only takes the lines of its interruption.
    ctx.db.refresh(ctx.run, attribute_names=["interrupted"])
    ctx.log(step="disk_pulled" if ctx.run.interrupted else "restore", message=message, stream="stderr")


def _tidy_up(ctx: RunContext, row: GuestRestore, *, finished_well: bool) -> None:
    try:
        settle(ctx.db, row, finished_well=finished_well)
    except (ProxmoxGone, RuntimeError, httpx.HTTPError) as exc:
        logger.info("Restore %s not tidied up yet (%s)", row.id, type(exc).__name__)
        row.clean_pending = True
        ctx.db.commit()
        _say(ctx, OUTCOME_UNKNOWN.format(target=row.target))
        return
    commands = list(row.commands or [])
    text = OUTCOMES[str(row.outcome)]
    first = commands.pop(0) if "{command}" in text and commands else ""
    _say(ctx, text.format(target=row.target, command=first))
    for command in commands:
        _say(ctx, FINISH_COMMAND.format(target=row.target, command=command))
    if row.clean_pending:
        _say(ctx, TRY_AGAIN.format(target=row.target))


def settle(db: Session, row: GuestRestore, *, finished_well: bool) -> None:
    """The task is over: reads what is left, removes what is certainly ours."""
    client, node = direct_backup._client(), direct_backup._node()
    if row.replace:
        _settle_replaced(client, node, row)
    else:
        row.clean_pending = True  # a stop of PBO in the middle: it goes on
        db.commit()
        _settle_new(db, client, node, row, finished_well)
    db.commit()


def _settle_replaced(client: Any, node: str, row: GuestRestore) -> None:
    config, before = _config(client, node, row), row.before or {}
    slots = restore_plan.slots(config, row.is_vm) if config is not None else {}
    former = before.get("slots") or {}
    unlock = [f"{_program(row)} unlock {row.vmid}"] if config is not None and config.get("lock") else []
    there = _volumes(client, node, row)
    whole = bool(former) and config is not None and slots == former and set(former.values()) - _outside(former) <= there
    row.outcome = ("locked" if unlock else "intact") if whole else "lost"
    row.commands = [*unlock, *_free_commands(there - set(before.get("volumes") or []) - set(slots.values()))]
    row.clean_pending = False


def _settle_new(db: Session, client: Any, node: str, row: GuestRestore, finished_well: bool) -> None:
    config = _config(client, node, row)
    retry = False
    if config is not None and not config.get("lock") and _is_ours(db, client, node, row, config, finished_well):
        retry = not _remove(db, client, node, row, finished_well)
        config = _config(client, node, row)
    extra = _volumes(client, node, row) - set((row.before or {}).get("volumes") or [])
    if config is None:
        row.commands = _free_commands(extra)
        row.outcome = "left" if extra else "removed"
        retry = retry and bool(extra)
    elif _is_ours(db, client, node, row, config, finished_well):
        # A lock is only removed by root (`skiplock`): the operator does it.
        unlock = [f"{_program(row)} unlock {row.vmid}"] if config.get("lock") else []
        named = set(restore_plan.slots(config, row.is_vm).values())
        row.commands = [*unlock, *_free_commands(extra - named), f"{_program(row)} destroy {row.vmid}"]
        row.outcome = "left"
    else:
        row.commands, row.outcome, retry = [], "unsure", False
    row.clean_pending = retry and datetime.utcnow() - (row.finished_at or datetime.utcnow()) < RETRY_FOR


def _program(row: GuestRestore) -> str:
    return "qm" if row.is_vm else "pct"


def _free_commands(volumes: set[str]) -> list[str]:
    return [f"pvesm free {volume}" for volume in sorted(volumes)]


def _volumes(client: Any, node: str, row: GuestRestore) -> set[str]:
    """What this number owns now, on the storages of the photograph only."""
    storages = (row.before or {}).get("storages") or []
    return {volume for storage in storages for volume in direct_backup._ask(lambda name=storage: client.guest_volumes(node, name, row.vmid))}


def _is_ours(db: Session, client: Any, node: str, row: GuestRestore, config: dict[str, Any], finished_well: bool) -> bool:
    """All of it, read now: the number was free, the task is over, nobody else made
    a machine with it since, it is stopped, without a snapshot, and it is still
    what Proxmox reserves a number with, or the machine our task finished."""
    if not (row.before or {}).get("free") or not _only_ours(db, client, node, row):
        return False
    if row.upid is None or _task(client, node, row.upid).get("status") != "stopped":
        return False
    if direct_backup._ask(lambda: client.guest_status(node, _kind(row), row.vmid)).get("status") != "stopped":
        return False
    if direct_backup._ask(lambda: client.guest_snapshots(node, _kind(row), row.vmid)):
        return False
    keys = {key: str(value) for key, value in config.items() if key != "digest" and value not in (None, "", {}, [])}
    return finished_well or config.get("lock") == "create" or keys in _RESERVATIONS


def _task(client: Any, node: str, upid: str) -> dict[str, Any]:
    """Empty when Proxmox no longer knows this task: it then proves nothing."""
    try:
        return direct_backup._ask(lambda: client.task_status(node, upid))
    except RuntimeError as exc:
        if "no such task" not in str(exc):  # PVE/API2/Tasks.pm `read_task_status`
            raise
        return {}


def _remove(db: Session, client: Any, node: str, row: GuestRestore, finished_well: bool) -> bool:
    """One exact volume after the other, then the configuration (with the disks it
    names, for a finished machine). Everything is read again before each one."""
    known, asked = set((row.before or {}).get("volumes") or []), set()
    try:
        while (config := _config(client, node, row)) is not None:
            if config.get("lock") or not _is_ours(db, client, node, row, config, finished_well):
                return False
            extra = sorted(_volumes(client, node, row) - known - set(restore_plan.slots(config, row.is_vm).values()))
            target = extra[0] if extra else row.target
            if target in asked:
                return False  # Proxmox says it is done, and it is still there
            asked.add(target)
            if extra:
                upid = client.delete_volume(node, target.partition(":")[0], target)
            else:
                upid = client.delete_guest(node, _kind(row), row.vmid)
            if not _is_done(client, node, str(upid)):
                return False
        return True
    except (RuntimeError, httpx.HTTPError) as exc:
        logger.warning("What restore %s left is not removed yet (%s)", row.id, exc)
        return False


def _is_done(client: Any, node: str, upid: str) -> bool:
    deadline = time.monotonic() + direct_backup.STOP_PATIENCE
    while time.monotonic() < deadline:
        task = client.task_status(node, upid)
        if task.get("status") == "stopped":
            return vzdump.is_success(str(task.get("exitstatus") or ""))
        time.sleep(direct_backup.POLL_SECONDS)
    return False


def _outside(slots: dict[str, str]) -> set[str]:
    return {volume for volume in slots.values() if volume.startswith("/")}


def _config(client: Any, node: str, row: GuestRestore) -> dict[str, Any] | None:
    try:
        return direct_backup._ask(lambda: client.guest_config(node, _kind(row), row.vmid))
    except RuntimeError as exc:
        if direct_backup._http_code(exc) == 500 and "does not exist" in str(exc):
            return None
        raise


def _only_ours(db: Session, client: Any, node: str, row: GuestRestore) -> bool:
    """No other task made a machine with this number since the request. The clock
    of the host may differ by some seconds: an earlier restore of PBO does not count."""
    earlier = set(db.scalars(select(GuestRestore.upid).where(GuestRestore.vmid == row.vmid, GuestRestore.finished_at < row.launching_at)))
    since = direct_contents.epoch(row.launching_at) - 5 if row.launching_at else 0
    for task in direct_backup._ask(lambda: client.list_tasks(node, source="all", vmid=row.vmid, since=since, limit=100)):
        match = vzdump.parse_upid(task.get("upid"))
        if match and match["type"] in _MAKERS and task["upid"] not in {row.upid, *earlier}:
            return False
    return True


def settle_leftovers(db: Session) -> None:
    """What a run could not tidy up: Proxmox did not answer, a volume was busy, PBO
    stopped. Also a restore still open although its run is over or deleted. Asked
    by the watch, whether a disk is plugged in or not."""
    active = select(ExternalBackupRun.id).where(ExternalBackupRun.status.in_(direct_backup.ACTIVE_RUN))
    unsettled = or_(GuestRestore.clean_pending.is_(True), GuestRestore.status == "running")
    rows = list(db.scalars(select(GuestRestore).where(unsettled, or_(GuestRestore.run_id.is_(None), GuestRestore.run_id.not_in(active)))))
    for row in rows:
        if run_control.is_executing(row.run_id):
            continue  # over, but its thread is still tidying up
        try:
            db.refresh(row)  # that thread may have ended since the list was read
            if row.clean_pending or row.status == "running":
                _settle_later(db, row)
        except (ProxmoxGone, RuntimeError, httpx.HTTPError) as exc:
            db.rollback()
            logger.info("Restore %s not tidied up yet (%s)", row.id, type(exc).__name__)


def _settle_later(db: Session, row: GuestRestore) -> None:
    client, node = direct_backup._client(), direct_backup._node()
    if row.upid is None and row.launching_at is not None:
        row.upid = _find_task(db, row)
        db.commit()
    task = _task(client, node, row.upid) if row.upid is not None else {}
    if row.upid is not None and task and task.get("status") != "stopped":
        client.stop_task(node, row.upid)
        return
    finished_well = vzdump.is_success(str(task.get("exitstatus") or ""))
    if row.status == "running":
        run = db.get(ExternalBackupRun, row.run_id) if row.run_id is not None else None
        row.finished_at, row.speed = datetime.utcnow(), None
        if finished_well:  # nobody asked to undo it: the machine is complete, and stays
            row.status, row.clean_pending, row.volumes = "done", False, _new_names(row)
            db.commit()
            return
        cancelled = run is not None and run.current_step == run_control.CANCELLED_STEP
        row.status = "interrupted" if run is not None and run.interrupted else "cancelled" if cancelled else "failed"
    settle(db, row, finished_well=finished_well)


async def watch(session_factory: Callable[[], Session], interval_seconds: float = 30.0) -> None:
    """PBS mode (the watch of the disks does it in direct mode): the restores that
    a stop of PBO left unfinished go on, then what is left is removed."""

    from app.services.engine_watch import in_thread

    def once() -> None:
        with session_factory() as db:
            settle_leftovers(db)

    to_resume = True
    while True:
        try:
            if to_resume:
                await in_thread(direct_backup.resume_runs, session_factory, frozenset({"restore"}))
                to_resume = False
            await in_thread(once)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Restore watch failed (%s)", type(exc).__name__)
        await asyncio.sleep(interval_seconds)


def public(db: Session, row: GuestRestore) -> dict[str, Any]:
    """For the run window and the history."""
    copy = db.get(DirectCopy, row.copy_id) if row.copy_id and row.status == "waiting" else None
    base = get_settings().pve_api_url.rstrip("/").removesuffix("/api2/json")
    return {
        "copy_name": row.file_name,
        "guest": row.guest,
        "target": row.target,
        "name": row.name,
        "replace": row.replace,
        "unique": row.unique,
        "status": row.status,
        "percent": copy.percent if copy else row.percent,
        "speed": copy.speed if copy else row.speed,
        "written_bytes": copy.written_bytes if copy else row.written_bytes,
        "size_bytes": row.size_bytes,
        "outcome": row.outcome,
        "commands": row.commands or [],
        "clean_pending": row.clean_pending,
        "code": row.code,
        "reason": row.reason,
        "url": f"{base}/#v1:0:={_kind(row)}%2F{row.vmid}" if base and row.status == "done" else None,
    }
