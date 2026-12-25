"""BACKUP_MODE=direct: putting one VM or container back in Proxmox (Phase 8.5).

One Proxmox task, started with the token of PBO (`POST /nodes/{node}/qemu` or
`/lxc`), from a backup of the storage of the disk. services/restore_plan.py says
what is refused; this module does the work and tidies up.

Rules:

* a damaged backup is never restored; one that was never read back is read first,
  and a machine is only replaced by a backup this very run has read back;
* everything is examined again just before the request;
* `launching_at` is committed before the request, the UPID right after: a restart
  of PBO follows the same task and never starts a second one;
* the machine is never started, a lock is never removed;
* Proxmox removes itself what a failed restore created. PBO reads what is left
  and shows the exact commands. It only deletes a machine that its own finished
  task created when the operator cancelled in the meantime.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any

import httpx
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import DirectCopy, ExternalBackupRun, ExternalDisk, GuestRestore
from app.services import direct_backup, direct_contents, direct_verify, restore_plan, run_control, vzdump
from app.services.direct_backup import CopyFailure, ProxmoxGone
from app.services.direct_disks import DirectFailure
from app.services.engines.base import RestoreRequest, RunContext

logger = logging.getLogger(__name__)

TASK_TYPES = {"qemu": "qmrestore", "lxc": "vzrestore"}
# Any task that may have made or changed the machine of this number since.
_MAKERS = frozenset({"qmrestore", "vzrestore", "qmcreate", "vzcreate", "qmclone", "vzclone", "qmigrate", "vzmigrate"})

# Journal lines, coded in run_log.PBO_MESSAGES.
CHECKED = "Backup already read back and good: it is not read again."
TO_NEW = "Restoring {guest} to the number {vmid}: {file}"
TO_REPLACE = "Restoring {guest} over the existing machine, whose current content is replaced: {file}"
NOT_RESTORED = "Warning: {volume} of {guest} is not restored ({reason}): {path}"
TASK_STARTED = "Proxmox restore task started: {upid}"
FOLLOWED = "The restore was started before PBO stopped: PBO follows it again."
DONE = "{target} is restored, in {seconds} s. It is not started."
REFUSED = "The restore was not started ({code}): {reason}"
BAD_COPY = "The backup of {guest} is damaged: nothing was restored."
UNKNOWN_COPY = "The backup of {guest} could not be read back: nothing was restored."
FAILED = "The restore of {guest} failed: {reason}"
DISK_UNAVAILABLE = "The disk is no longer mounted on the Proxmox host: the restore stopped."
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
OUTCOME_UNKNOWN = "PBO cannot say yet what is left of {target}: it looks again as soon as Proxmox answers."

_PROGRESS = re.compile(r"^progress (?P<percent>\d{1,3})% \(read (?P<read>\d+) bytes, duration (?P<seconds>\d+) sec\)")
_USEFUL = re.compile(
    r"^(?:recovering backed-up configuration|restoring '|extracting archive|merging backed-up|Total bytes read|total bytes read"
    r"|space reduction|new volume ID is|restore-|rescan|skipping custom lxc|Detected container|WARN|warning|unable to|error)",
    re.IGNORECASE,
)


def row_of(db: Session, run_id: int) -> GuestRestore | None:
    return db.scalar(select(GuestRestore).where(GuestRestore.run_id == run_id).limit(1))


def _kind(row: GuestRestore) -> str:
    return "qemu" if row.is_vm else "lxc"


# --- before the run ----------------------------------------------------------------------------


def check(db: Session, disk: ExternalDisk, request: RestoreRequest) -> dict[str, Any]:
    """The examination of the start: `reasons` empty = the run is created."""
    from app.services.backup_readiness import direct_agent_reasons

    if reasons := direct_agent_reasons(db, disk) or direct_contents.busy_reasons(disk):
        return {"reasons": reasons}
    return restore_plan.examine(db, disk, request, final=True)


def record(db: Session, run: ExternalBackupRun, disk: ExternalDisk, request: RestoreRequest, plan: dict[str, Any]) -> None:
    """In the transaction that creates the run; `plan` is the answer of `check`."""
    copy = restore_plan.own_copy(db, disk, request.copy)
    db.add(
        GuestRestore(
            run_id=run.id,
            disk_id=disk.id,
            partuuid=disk.direct.partuuid,
            file_name=request.copy,
            copy_id=copy.id if copy else None,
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


def restore(ctx: RunContext) -> str:
    """The step of the run; its final message. PBO restarted: goes on."""
    from app.services.external_backups import RunInterrupted

    row = row_of(ctx.db, ctx.run.id)
    if row is None:
        raise CopyFailure("restore_failed", FAILED.format(guest="-", reason="the request is lost"))
    if row.status == "done":
        return _done_message(row)
    try:
        if row.launching_at is not None and row.upid is None:
            row.upid = _find_task(ctx.db, row)
            ctx.db.commit()
        if row.upid is not None:
            ctx.log(step="restore", message=FOLLOWED)
        else:
            _examine_again(ctx, row)  # before a reading that may last hours
            _verify(ctx, row)
            _launch(ctx, row)
        exitstatus, errors = _follow(ctx, row)
        if vzdump.is_success(exitstatus):
            direct_backup.checkpoint(ctx)  # cancelled while the task was ending
    except (RunInterrupted, run_control.RunCancelled, CopyFailure) as exc:
        _stop(ctx, row, exc)
        raise
    except ProxmoxGone:
        row.clean_pending = row.upid is not None
        _close(ctx, row, "failed", "unreachable", UNREACHABLE)
        raise CopyFailure("restore_proxmox_unreachable", UNREACHABLE) from None
    except (RuntimeError, httpx.HTTPError) as exc:
        row.clean_pending = row.upid is not None
        reason = " ".join(str(exc).split())[: vzdump.MAX_LINE]
        _close(ctx, row, "failed", "restore_failed", reason)
        raise CopyFailure("restore_failed", FAILED.format(guest=row.guest, reason=reason)) from None
    if not vzdump.is_success(exitstatus):
        _failed(ctx, row, errors, exitstatus)
    return _succeeded(ctx, row)


def _verify(ctx: RunContext, row: GuestRestore) -> None:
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


def _examine_again(ctx: RunContext, row: GuestRestore) -> dict[str, Any]:
    if not _is_mounted(ctx):
        raise CopyFailure("restore_disk_unavailable", DISK_UNAVAILABLE)
    plan = restore_plan.examine(ctx.db, ctx.disk, _request(row), final=True)
    if plan["reasons"]:
        reason = plan["reasons"][0]
        # The run window translates the code: only the values go with it.
        row.code, row.reason = reason["code"], reason.get("volumes") or reason.get("command")
        raise CopyFailure("restore_refused", REFUSED.format(code=reason["code"], reason=_with_command(reason)))
    return plan


def _launch(ctx: RunContext, row: GuestRestore) -> None:
    db, client, node = ctx.db, direct_backup._client(), direct_backup._node()
    direct_backup.checkpoint(ctx)
    plan = _examine_again(ctx, row)  # nothing was destroyed yet: the last look
    storage_id = str(ctx.disk.direct.storage_id)
    volume = f"{storage_id}:backup/{row.file_name}"
    saved = restore_plan.read_saved(client.backup_config(node, volume), row.is_vm)
    row.unique, row.name = plan["unique"], plan["name"]
    row.before = _photograph(client, node, row, [target["id"] for target in plan["targets"]])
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


def _is_mounted(ctx: RunContext) -> bool:
    try:
        state = direct_backup.disk_state(ctx)
    except DirectFailure:
        return False
    return bool(state["mounted"] and state["volume_found"])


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


def _follow(ctx: RunContext, row: GuestRestore) -> tuple[str, list[str]]:
    """Until the task ends: its exit status and its errors."""
    client, node, upid = direct_backup._client(), direct_backup._node(), str(row.upid)
    errors: list[str] = []
    seen, checked = 0, float("-inf")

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
                _read_line(ctx, row, text, errors, fresh=number > row.log_line)
            if len(lines) < vzdump.LOG_CHUNK:
                break
        row.log_line = max(row.log_line, seen)
        if task.get("status") == "stopped":
            ctx.db.commit()
            return str(task.get("exitstatus") or ""), errors
        if time.monotonic() - checked >= direct_backup.DISK_CHECK_SECONDS:
            checked = time.monotonic()
            try:
                state = direct_backup.disk_state(ctx)  # pulled out: RunInterrupted
            except DirectFailure:
                state = None  # the agent restarts: the restore does not need it
            if state is not None and not state["mounted"]:
                raise CopyFailure("restore_disk_unavailable", DISK_UNAVAILABLE)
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


def _read_line(ctx: RunContext, row: GuestRestore, text: str, errors: list[str], *, fresh: bool) -> None:
    text = " ".join(text.split())[: vzdump.MAX_LINE]
    if match := _PROGRESS.match(text):
        row.percent, row.written_bytes = min(100.0, float(match["percent"])), int(match["read"])
        if int(match["seconds"]):
            row.speed = f"{row.written_bytes / int(match['seconds']) / 1024**2:.1f} MiB/s"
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
    row.volumes = _new_names(ctx, row)
    row.percent = 100.0 if row.is_vm else None
    _close(ctx, row, "done", None, None)
    from app.services.proxmox_sync import sync_proxmox_inventory

    try:
        sync_proxmox_inventory(ctx.db)
    except Exception as exc:  # noqa: BLE001 - read again by the next synchronisation
        ctx.db.rollback()
        logger.info("Inventory not read after restore %s (%s)", row.id, type(exc).__name__)
    return _done_message(row)


def _new_names(ctx: RunContext, row: GuestRestore) -> dict[str, list[str]] | None:
    """What each volume of the backup became (restore_plan._former_volumes)."""
    client, node = direct_backup._client(), direct_backup._node()
    try:
        saved = restore_plan.read_saved(client.backup_config(node, f"{ctx.disk.direct.storage_id}:backup/{row.file_name}"), row.is_vm)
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


def _failed(ctx: RunContext, row: GuestRestore, errors: list[str], exitstatus: str) -> None:
    reason = "; ".join(errors[:2]) or exitstatus or "unknown reason"
    restarted = direct_backup._host_restarted(row)
    if not restarted:
        try:  # pulled out, or unmounted by someone: said first
            state = direct_backup.disk_state(ctx)
        except DirectFailure:
            state = None
        if state is not None and not state["mounted"]:
            _close(ctx, row, "failed", "disk_unavailable", reason)
            _tidy_up(ctx, row, finished_well=False)
            raise CopyFailure("restore_disk_unavailable", DISK_UNAVAILABLE)
    _close(ctx, row, "failed", vzdump.cause(reason).replace("copy_failed", "restore_failed"), reason)
    _tidy_up(ctx, row, finished_well=False)
    if row.outcome == "lost":
        raise CopyFailure("restore_machine_lost", OUTCOMES["lost"].format(target=row.target))
    if restarted:
        raise CopyFailure("restore_host_restarted", HOST_RESTARTED.format(guest=row.guest))
    raise CopyFailure("restore_failed", FAILED.format(guest=row.guest, reason=reason))


def _stop(ctx: RunContext, row: GuestRestore, why: Exception) -> None:
    """The run ends while the task runs, or before it started."""
    status = "failed" if isinstance(why, CopyFailure) else "cancelled" if isinstance(why, run_control.RunCancelled) else "interrupted"
    if row.status not in {"waiting", "running"}:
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
        row.volumes = _new_names(ctx, row)
        _close(ctx, row, "done", None, None)
        _say(ctx, _done_message(row))
        return
    _close(ctx, row, status, None, None)
    _tidy_up(ctx, row, finished_well=finished_well)


# --- what is left -----------------------------------------------------------------------------------------


def _photograph(client: Any, node: str, row: GuestRestore, targets: list[str]) -> dict[str, Any]:
    """What exists under this number before the task: the only way to tell, after
    it, what this restore made."""
    slots: dict[str, str] = {}
    if row.replace:
        slots = restore_plan.slots(client.guest_config(node, _kind(row), row.vmid), row.is_vm)
    storages = sorted({*targets, *(volume.partition(":")[0] for volume in slots.values() if not volume.startswith("/"))})
    volumes = [volume for storage in storages for volume in client.guest_volumes(node, storage, row.vmid)]
    return {"storages": storages, "slots": slots, "volumes": volumes}


def _say(ctx: RunContext, message: str) -> None:
    # An interrupted run only takes the lines of its interruption.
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


def settle(db: Session, row: GuestRestore, *, finished_well: bool) -> None:
    """The task is over: reads what is left, removes what is certainly ours."""
    client, node = direct_backup._client(), direct_backup._node()
    config = _config(client, node, row)
    if finished_well and not row.replace and config is not None:
        if _only_ours(client, node, row) and not config.get("lock") and _delete(client, node, row):
            config = _config(client, node, row)
    before = row.before or {}
    known = set(before.get("volumes") or [])
    there = {volume for storage in before.get("storages") or [] for volume in direct_backup._ask(lambda name=storage: client.guest_volumes(node, name, row.vmid))}
    program = "qm" if row.is_vm else "pct"
    if row.replace:
        slots = restore_plan.slots(config, row.is_vm) if config is not None else {}
        former = before.get("slots") or {}
        used = set(slots.values())
        extra = [f"pvesm free {volume}" for volume in sorted(there - known - used)]
        unlock = [f"{program} unlock {row.vmid}"] if config is not None and config.get("lock") else []
        whole = bool(former) and config is not None and slots == former and set(former.values()) - _outside(former) <= there
        row.outcome = ("locked" if unlock else "intact") if whole else "lost"
        row.commands = [*unlock, *extra]
    elif config is None:
        row.commands = [f"pvesm free {volume}" for volume in sorted(there - known)]
        row.outcome = "left" if row.commands else "removed"
    elif _only_ours(client, node, row) and (config.get("lock") == "create" or finished_well):
        all_ours = " --destroy-unreferenced-disks 1" if not known else ""
        unlock = [f"{program} unlock {row.vmid}"] if config.get("lock") else []
        row.commands, row.outcome = [*unlock, f"{program} destroy {row.vmid}{all_ours}"], "left"
    else:
        row.commands, row.outcome = [], "unsure"
    row.clean_pending = False
    db.commit()


def _outside(slots: dict[str, str]) -> set[str]:
    return {volume for volume in slots.values() if volume.startswith("/")}


def _config(client: Any, node: str, row: GuestRestore) -> dict[str, Any] | None:
    try:
        return direct_backup._ask(lambda: client.guest_config(node, _kind(row), row.vmid))
    except RuntimeError as exc:
        if direct_backup._http_code(exc) == 500 and "does not exist" in str(exc):
            return None
        raise


def _only_ours(client: Any, node: str, row: GuestRestore) -> bool:
    """This number was free, and no other task made a machine with it since."""
    since = direct_contents.epoch(row.launching_at) - 5 if row.launching_at else 0
    for task in direct_backup._ask(lambda: client.list_tasks(node, source="all", vmid=row.vmid, since=since, limit=100)):
        match = vzdump.parse_upid(task.get("upid"))
        if match and match["type"] in _MAKERS and task["upid"] != row.upid:
            return False
    return True


def _delete(client: Any, node: str, row: GuestRestore) -> bool:
    """The machine our task finished while the operator was cancelling."""
    try:
        if client.guest_status(node, _kind(row), row.vmid).get("status") != "stopped":
            return False
        upid = str(client.delete_guest(node, _kind(row), row.vmid))
        deadline = time.monotonic() + direct_backup.STOP_PATIENCE
        while time.monotonic() < deadline:
            task = client.task_status(node, upid)
            if task.get("status") == "stopped":
                return vzdump.is_success(str(task.get("exitstatus") or ""))
            time.sleep(direct_backup.POLL_SECONDS)
    except (RuntimeError, httpx.HTTPError) as exc:
        logger.warning("Machine of restore %s not deleted (%s)", row.id, exc)
    return False


def settle_leftovers(db: Session) -> None:
    """What a run could not tidy up because Proxmox did not answer. Asked by the
    watch, whether the disk is plugged in or not."""
    active = select(ExternalBackupRun.id).where(ExternalBackupRun.status.in_(direct_backup.ACTIVE_RUN))
    rows = db.scalars(select(GuestRestore).where(GuestRestore.clean_pending.is_(True), or_(GuestRestore.run_id.is_(None), GuestRestore.run_id.not_in(active))))
    client, node = direct_backup._client(), direct_backup._node()
    for row in list(rows):
        try:
            task = client.task_status(node, str(row.upid))
            if task.get("status") != "stopped":
                client.stop_task(node, str(row.upid))
                continue
            settle(db, row, finished_well=vzdump.is_success(str(task.get("exitstatus") or "")))
        except (ProxmoxGone, RuntimeError, httpx.HTTPError) as exc:
            db.rollback()
            logger.info("Restore %s not tidied up yet (%s)", row.id, type(exc).__name__)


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
