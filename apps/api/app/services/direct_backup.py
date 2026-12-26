"""BACKUP_MODE=direct: copying the VMs and containers onto the disk (Phase 8.4).

One vzdump task per machine, one after the other, started through the Proxmox
API on the storage of the disk (`pbo-<id>`). `engines/direct.py` calls this
module for the steps of a run; the disk itself (mount, eject, removal) stays in
direct_disks.py, what the disk needs and holds in direct_contents.py, what
vzdump prints in vzdump.py.

Rules:

* `prune-backups=keep-all=1` goes with every task: without it, Proxmox applies
  the retention of the storage or of /etc/vzdump.conf and deletes old backups;
* the disk (right volume, mounted) and its storage (active) are read again
  before each machine; the database alone is never trusted;
* `launching_at` is committed before the task is asked, its UPID right after: a
  restart of PBO finds the task again and never starts the same copy twice;
* a copy counts when its task ended well AND its file is there, not empty;
* a finished backup is never deleted here (direct_retention.py does it, after a
  success). An unfinished file is, by the host agent, by its exact name and only
  once its task is over;
* one machine that fails does not lose the others: the next steps run for what
  was copied, then the run ends as a partial failure (`ctx.failure`);
* the lock of a machine is never removed: the command is shown.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any

import httpx
from fastapi import HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import BackupRunStatus, DirectCopy, ExternalBackupRun, ExternalDisk
from app.services import direct_contents, direct_disks, guest_volumes, run_control, vzdump
from app.services.direct_disks import DirectFailure
from app.services.engines.base import RunContext
from app.services.proxmox_client import ProxmoxClient

logger = logging.getLogger(__name__)

POLL_SECONDS = 2.0
DISK_CHECK_SECONDS = 10.0
# A restart of the host agent or of the Proxmox services does not end a run.
AGENT_PATIENCE = 300.0
PROXMOX_PATIENCE = 600.0
STOP_PATIENCE = 300.0
LOCK_PATIENCE = 30.0
FIND_ATTEMPTS = 4
CLEAN_ATTEMPTS = 10
# Never fill the disk to the last byte: ext4 and the next log need some.
RESERVE_BYTES = 1024**3

FINAL = frozenset({"done", "failed", "cancelled", "interrupted", "skipped"})
ACTIVE_RUN = (BackupRunStatus.PENDING, BackupRunStatus.RUNNING)

# Parameters of every task. None of them needs root or another privilege
# (docs/PERMISSIONS.md); tmpdir, dumpdir, script and job-id are never sent.
VZDUMP_OPTIONS: dict[str, Any] = {"mode": "snapshot", "compress": "zstd", "prune-backups": "keep-all=1"}
# PBO tells the result of the whole run: Proxmox must not send a message for each
# machine. "none" only exists on PVE 9; with this pair and no address, both
# versions stay silent unless /etc/vzdump.conf holds a `mailto` and a copy fails.
QUIET_OPTIONS: dict[str, Any] = {"notification-mode": "legacy-sendmail", "mailnotification": "failure"}

# Journal lines, coded in run_log.PBO_MESSAGES.
MOUNTING = "Making sure the disk is mounted on the Proxmox host."
READY = "The disk is mounted, its Proxmox storage is `{storage}`."
MOUNT_FAILED = "The disk could not be mounted: {reason}"
COPYING = "Copying {guest} ({n}/{total})."
STILL_COPYING = "The copy of {guest} was started before PBO stopped: PBO follows it again."
TASK_STARTED = "vzdump task started for {guest}: {upid}"
LOCK_WAIT = "Another backup is running on this Proxmox host: vzdump waits for it to finish."
LOCK_GOT = "The other backup is over: vzdump goes on."
COPIED = "Copy of {guest} completed: {size} bytes in {seconds} s."
FAILED = "Copy of {guest} failed ({code}): {reason}"
EXCLUDED = "Warning: Proxmox does not save {volume} of {guest} ({reason}): {path}"
SUMMARY = "Copied {done} of {total} machine(s): {size} bytes in {seconds} s."
PARTIAL = "{failed} of {total} machine(s) could not be copied: {guests}."
NONE_COPIED = "No machine could be copied: {guests}."
NO_SPACE = "Not enough space left to copy {guest}: about {needed} bytes needed, {free} bytes free. Nothing was deleted: remove backups you no longer need from the Proxmox storage `{storage}`, or use a larger disk."
DISK_FULL = "The disk is full: {guest} could not be copied. The backups already on the disk are intact."
DISK_UNAVAILABLE = "The disk is no longer mounted on the Proxmox host: the copy stopped."
STORAGE_UNAVAILABLE = "The Proxmox storage `{storage}` is not active: nothing more is copied."
PROXMOX_UNREACHABLE = "Proxmox does not answer any more: PBO stopped following the copy."
AGENT_UNREACHABLE = "The host agent does not answer any more: nothing more is copied."
HOST_RESTARTED = "The Proxmox host restarted during the copy of {guest}: this copy is lost."
FILE_REMOVED = "Unfinished file removed from the disk: {file}"
FILE_KEPT = "The unfinished file of {guest} is still on the disk: PBO removes it as soon as it can."
LOG_REMOVED = "Log of an earlier copy removed from the disk: {file}"
INVENTORY_KNOWN = "Warning: the list of machines could not be read again in Proxmox: the last known one is used."
GUEST_GONE = "Warning: {guest} no longer exists on this Proxmox host: skipped."
GUEST_LOCKED = "{guest} is still locked by this backup. On the Proxmox host, run: {command}"


class CopyFailure(HTTPException):
    """Ends the run: its code becomes the step of the run, translated by the UI."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(status_code=status.HTTP_409_CONFLICT, detail=message)


class ProxmoxGone(Exception):
    """Proxmox did not answer for longer than a restart of its services takes."""


# --- Proxmox ---------------------------------------------------------------------------


def _client() -> ProxmoxClient:
    return ProxmoxClient()


def _node() -> str:
    return get_settings().pve_node_name


def _http_code(exc: Exception) -> int | None:
    match = re.match(r"HTTP (\d{3})\b", str(exc))
    return int(match[1]) if match else None


def is_silence(exc: Exception) -> bool:
    """No answer, as opposed to an error Proxmox explains."""
    code = _http_code(exc) or 0
    return isinstance(exc, httpx.TransportError) or code in {502, 503, 504} or code >= 595


def _ask(action: Callable[[], Any], checkpoint: Callable[[], None] | None = None) -> Any:
    """Asks again while Proxmox is silent, for PROXMOX_PATIENCE at most."""
    deadline = time.monotonic() + PROXMOX_PATIENCE
    while True:
        try:
            return action()
        except Exception as exc:  # noqa: BLE001 - httpx and RuntimeError, sorted below
            if not is_silence(exc):
                raise
            if time.monotonic() >= deadline:
                raise ProxmoxGone(str(exc)) from None
        if checkpoint:
            checkpoint()
        time.sleep(POLL_SECONDS)


def tasks_using(storage_id: str) -> list[str]:
    """UPIDs of the running vzdump tasks that write on this storage, PBO's own
    or not. Which storage a task uses is only written in its log."""
    client, node = _client(), _node()
    found = []
    for task in client.list_tasks(node, source="active", typefilter="vzdump", limit=50):
        upid = str(task.get("upid") or "")
        if not vzdump.parse_upid(upid) or task.get("endtime"):
            continue
        log = vzdump.TaskLog(vmid="", is_vm=True)
        for line in client.task_log(node, upid, 0, 50):
            log.feed(str(line.get("t") or ""))
        if log.storage == storage_id:
            found.append(upid)
    return found


# --- the run ------------------------------------------------------------------------------------


def copies_of(db: Session, run_id: int) -> list[DirectCopy]:
    return list(db.scalars(select(DirectCopy).where(DirectCopy.run_id == run_id).order_by(DirectCopy.position)))


def checkpoint(ctx: RunContext) -> None:
    from app.services.external_backups import check_interrupted

    check_interrupted(ctx.db, ctx.run)


def make_available(ctx: RunContext) -> None:
    """Unlocks and mounts the disk when it is not. A copy found running after a
    restart of PBO needs nothing: the disk is mounted, or this copy is lost."""
    from app.services.guest_restores import row_of

    disk = ctx.disk
    restoring = row_of(ctx.db, ctx.run.id) if ctx.run.restore else None
    if restoring is not None and restoring.status == "running":
        return
    if any(copy.status == "running" for copy in copies_of(ctx.db, ctx.run.id)) or direct_disks.is_leaving(disk, ctx.run):
        return
    ctx.log(step="direct_mount", message=MOUNTING)
    try:
        direct_disks.make_ready(ctx.db, disk, lambda: checkpoint(ctx))
    except DirectFailure as exc:
        raise CopyFailure("direct_mount_failed", MOUNT_FAILED.format(reason=exc.message)) from None
    ctx.log(step="direct_mount", message=READY.format(storage=disk.direct.storage_id))


def copy_all(ctx: RunContext) -> None:
    from app.services.external_backup_execution import ExternalBackupExecutionStep
    from app.services.external_backups import RunInterrupted

    db, run = ctx.db, ctx.run
    copies = copies_of(db, run.id) or _plan_copies(ctx)
    failure = None
    try:
        for copy in copies:
            if copy.status not in FINAL:
                _copy_one(ctx, copy, len(copies))
    except (RunInterrupted, run_control.RunCancelled, CopyFailure) as exc:
        for copy in copies:
            if copy.status == "waiting":
                copy.status = "skipped"
        db.commit()
        failure = exc if isinstance(exc, CopyFailure) and exc.code == "copy_disk_full" else None
        if failure is None:
            if not isinstance(exc, RunInterrupted) and any(copy.status == "done" for copy in copies):
                ctx.log(step="copy", message=_summary(run, copies))
            raise
    failed = [copy for copy in copies if copy.status == "failed"]
    if not any(copy.status == "done" for copy in copies):
        raise failure or CopyFailure("copy_failed", NONE_COPIED.format(guests=", ".join(copy.guest for copy in failed or copies) or "-"))
    if failed:
        # PBO restarted after the copies: the same end is found again.
        full = next((copy for copy in failed if copy.code == "disk_full"), None)
        if full is not None:
            failure = failure or CopyFailure("copy_disk_full", DISK_FULL.format(guest=full.guest))
        else:
            guests = ", ".join(copy.guest for copy in failed)
            failure = CopyFailure("copy_partial", PARTIAL.format(failed=len(failed), total=_wanted(copies), guests=guests))
    ctx.failure = failure
    ctx.store = ctx.disk.direct.storage_id
    ctx.prepare = ExternalBackupExecutionStep("", None, None, "", "", None)
    ctx.export = ExternalBackupExecutionStep(_summary(run, copies), None, None, "vzdump", "", 0)


def _wanted(copies: list[DirectCopy]) -> int:
    """A machine that no longer exists is not one that is missing."""
    return sum(copy.code != "guest_gone" for copy in copies)


def _summary(run: ExternalBackupRun, copies: list[DirectCopy]) -> str:
    done = [copy for copy in copies if copy.status == "done"]
    seconds = max(0, int((datetime.utcnow() - run.started_at).total_seconds()))
    return SUMMARY.format(done=len(done), total=_wanted(copies), size=sum(copy.size_bytes or 0 for copy in done), seconds=seconds)


def _plan_copies(ctx: RunContext) -> list[DirectCopy]:
    """The machines that exist now: new ones are copied, deleted ones are not."""
    from app.services.proxmox_sync import sync_proxmox_inventory

    try:
        sync_proxmox_inventory(ctx.db)
    except Exception as exc:  # noqa: BLE001 - whatever Proxmox answers, the known list is used
        ctx.db.rollback()
        logger.warning("Inventory not read before run %s (%s)", ctx.run.id, exc)
        ctx.log(step="copy", message=INVENTORY_KNOWN)
    guests = direct_contents.select_guests(ctx.db, ctx.run.group_filter)
    found = {direct_contents.guest_of(vm) for vm in guests}
    for item in ctx.run.group_filter or []:
        if (guest := str(item).removeprefix("group:")) not in found:
            ctx.log(step="copy", message=GUEST_GONE.format(guest=guest))
    copies = [
        DirectCopy(
            run_id=ctx.run.id,
            disk_id=ctx.disk.id,
            partuuid=ctx.disk.direct.partuuid,
            position=position,
            guest=direct_contents.guest_of(vm),
            name=vm.name,
            status="waiting",
            log_line=0,
            clean_pending=False,
        )
        for position, vm in enumerate(guests)
    ]
    ctx.db.add_all(copies)
    ctx.db.commit()
    _progress(ctx)
    return copies


def _progress(ctx: RunContext, current: DirectCopy | None = None) -> None:
    """On the run (bar, SSE). A container only counts once it is copied."""
    run = ctx.run
    copies = copies_of(ctx.db, run.id)
    over = [copy for copy in copies if copy.status in FINAL]
    running = current if current is not None and current.status == "running" else None
    now = datetime.utcnow()
    run.total_groups = len(copies)
    run.completed_groups = len(over)
    run.progress_percent = round(100 * (len(over) + ((running.percent or 0) / 100 if running else 0)) / len(copies), 1) if copies else None
    run.current_group = current.guest if current is not None else run.current_group
    run.current_speed = running.speed if running else None
    run.downloaded_bytes = sum(copy.size_bytes or 0 for copy in over if copy.status == "done") + ((running.written_bytes or 0) if running else 0)
    run.last_progress_at = now
    run.elapsed_seconds = max(0, int((now - run.started_at).total_seconds()))
    ctx.db.commit()


# --- one machine --------------------------------------------------------------------------------


def _copy_one(ctx: RunContext, copy: DirectCopy, total: int) -> None:
    from app.services.external_backups import RunInterrupted

    try:
        if copy.launching_at is not None and copy.upid is None:
            # PBO stopped between the request and the answer of Proxmox.
            copy.upid = _find_task(ctx, copy)
            ctx.db.commit()
        if copy.upid is not None:
            ctx.log(step="copy", message=STILL_COPYING.format(guest=copy.guest))
        elif not _launch(ctx, copy, total):
            return
        exitstatus, log = _follow(ctx, copy)
        _conclude(ctx, copy, exitstatus, log)
    except (RunInterrupted, run_control.RunCancelled, CopyFailure) as exc:
        if copy.upid is not None and copy.status not in FINAL:  # else `_conclude` said it all
            _stop(ctx, copy, exc)
        raise
    except ProxmoxGone:
        copy.clean_pending = copy.upid is not None
        _fail(ctx, copy, "unreachable", PROXMOX_UNREACHABLE)
        raise CopyFailure("copy_proxmox_unreachable", PROXMOX_UNREACHABLE) from None


def _is_gone(copy: DirectCopy) -> bool:
    """Deleted in Proxmox (or moved to another host) since the run started. Any
    other answer, or none, is not a proof."""
    try:
        _client().guest_config(_node(), "qemu" if copy.is_vm else "lxc", copy.vmid)
    except Exception as exc:  # noqa: BLE001
        return _http_code(exc) == 500 and "does not exist" in str(exc)
    return False


def _skip_gone(ctx: RunContext, copy: DirectCopy) -> None:
    copy.status, copy.code, copy.finished_at = "skipped", "guest_gone", datetime.utcnow()
    _progress(ctx, copy)
    ctx.log(step="copy", message=GUEST_GONE.format(guest=copy.guest))


def _require_ready(ctx: RunContext, copy: DirectCopy) -> dict[str, Any]:
    """The disk and its storage, asked now: right volume, mounted, active, room."""
    storage_id = str(ctx.disk.direct.storage_id)
    deadline = time.monotonic() + AGENT_PATIENCE
    while True:
        checkpoint(ctx)
        try:
            state = disk_state(ctx)
            break
        except DirectFailure as exc:
            if exc.code != "host_agent_unreachable":
                raise CopyFailure("copy_disk_unavailable", DISK_UNAVAILABLE) from None
            if time.monotonic() >= deadline:
                raise CopyFailure("copy_agent_unreachable", AGENT_UNREACHABLE) from None
        time.sleep(POLL_SECONDS)
    if not (state["mounted"] and state["volume_found"] and state["storage_id"] == storage_id):
        raise CopyFailure("copy_disk_unavailable", DISK_UNAVAILABLE)
    client, node = _client(), _node()
    for attempt in range(3):
        try:
            storage = _ask(lambda: client.storage_status(node, storage_id), lambda: checkpoint(ctx))
        except RuntimeError as exc:
            if _http_code(exc) is None:
                raise  # RunInterrupted
            storage = {}
        if storage.get("active") and storage.get("enabled"):
            break
        if attempt == 2:
            raise CopyFailure("copy_storage_unavailable", STORAGE_UNAVAILABLE.format(storage=storage_id))
        time.sleep(POLL_SECONDS)
    free = int((state.get("usage") or {}).get("free_bytes") or 0)
    needed = direct_contents.last_sizes(ctx.db, ctx.disk).get(copy.guest, 0) + RESERVE_BYTES
    if needed > free:
        message = NO_SPACE.format(guest=copy.guest, needed=needed, free=free, storage=storage_id)
        _fail(ctx, copy, "disk_full", message)
        raise CopyFailure("copy_disk_full", message)
    return state


def disk_state(ctx: RunContext) -> dict[str, Any]:
    """State of the disk on the host. Pulled out: the run is interrupted here."""
    ctx.db.refresh(ctx.disk.direct)
    state = direct_disks.host_state(ctx.disk)
    if not state["mounted"] and (state["dead"] or not state["present"]):
        direct_disks.pulled(ctx.db, ctx.disk)
        checkpoint(ctx)
    return state


def _launch(ctx: RunContext, copy: DirectCopy, total: int) -> bool:
    """Starts the task. False: Proxmox refused it, the next machine follows."""
    db, client, node = ctx.db, _client(), _node()
    state = _require_ready(ctx, copy)
    if _is_gone(copy):
        _skip_gone(ctx, copy)
        return False
    volumes = guest_volumes.of_guest(client, node, copy.guest, fresh=True)
    copy.excluded = volumes.excluded if volumes else []
    copy.used_before = int((state.get("usage") or {}).get("used_bytes") or 0)
    ctx.log(step="copy", message=COPYING.format(guest=copy.guest, n=copy.position + 1, total=total))
    for item in copy.excluded:
        ctx.log(step="copy", message=EXCLUDED.format(guest=copy.guest, **item))
    checkpoint(ctx)
    copy.status = "running"
    copy.started_at = copy.launching_at = datetime.utcnow()
    _progress(ctx, copy)  # committed before the request: see `_find_task`
    params = {"vmid": copy.vmid, "storage": str(ctx.disk.direct.storage_id), **VZDUMP_OPTIONS}
    try:
        try:
            upid = client.start_vzdump(node, {**params, **QUIET_OPTIONS})
        except RuntimeError as exc:
            if not (_http_code(exc) == 400 and "notification-mode" in str(exc)):
                raise
            upid = client.start_vzdump(node, params)  # PVE before 8.1
    except Exception as exc:  # noqa: BLE001 - sorted: no answer, or a refusal
        if not is_silence(exc):
            if vzdump.cause(str(exc)) == "guest_missing" and _is_gone(copy):
                _skip_gone(ctx, copy)
            else:
                _refused(ctx, copy, exc)
            return False
        upid = _find_task(ctx, copy)  # the request may have reached Proxmox
    if not vzdump.parse_upid(upid):
        _fail(ctx, copy, "launch_failed", "Proxmox did not start the task.")
        return False
    copy.upid = upid
    db.commit()
    ctx.log(step="copy", message=TASK_STARTED.format(guest=copy.guest, upid=upid))
    return True


def _refused(ctx: RunContext, copy: DirectCopy, exc: Exception) -> None:
    text = " ".join(str(exc).split())[: vzdump.MAX_LINE]
    if _http_code(exc) == 403:
        from app.services.pve_job_runs import role_command

        _fail(ctx, copy, "permission", f"the PBO token may not start this backup. On the Proxmox host, run: {role_command()}")
        return
    code = vzdump.cause(text)
    _fail(ctx, copy, "launch_failed" if code == "copy_failed" else code, text)


def _find_task(ctx: RunContext, copy: DirectCopy) -> str | None:
    known = set(ctx.db.scalars(select(DirectCopy.upid).where(DirectCopy.upid.is_not(None))))
    return find_task("vzdump", copy.vmid, copy.launching_at, known)


def find_task(kind: str, vmid: str, launching_at: datetime, known: set[str | None]) -> str | None:
    """The task PBO asked for but whose UPID it never received. No checkpoint in
    here: a task that may exist is found before the run is allowed to stop."""
    client, node, user = _client(), _node(), get_settings().pve_api_token_id
    since = direct_contents.epoch(launching_at) - 5
    for attempt in range(FIND_ATTEMPTS):
        if attempt:
            time.sleep(POLL_SECONDS)
        for task in _ask(lambda: client.list_tasks(node, source="all", typefilter=kind, vmid=vmid, since=since, limit=50)):
            match = vzdump.parse_upid(task.get("upid"))
            if match and match["type"] == kind and match["id"] == vmid and match["user"] == user and int(match["start"], 16) >= since and task["upid"] not in known:
                return str(task["upid"])
    return None


def _follow(ctx: RunContext, copy: DirectCopy) -> tuple[str, vzdump.TaskLog]:
    """Until the task ends; its exit status and what its log said."""
    client, node, upid = _client(), _node(), str(copy.upid)
    log = vzdump.TaskLog(copy.vmid, copy.is_vm)
    seen = 0
    waiting = False
    checked = float("-inf")
    written, written_at = copy.written_bytes or 0, time.monotonic()

    def ask(action: Callable[[], Any]) -> Any:
        return _ask(action, lambda: checkpoint(ctx))

    while True:
        try:
            task = ask(lambda: client.task_status(node, upid))
        except RuntimeError as exc:
            if _http_code(exc) is None:
                raise  # RunInterrupted
            logger.warning("vzdump task %s unknown to Proxmox (%s)", upid, exc)
            return "unknown task", log
        # The log is read after the status: once the task stopped, it is complete.
        while True:
            try:
                lines = ask(lambda: client.task_log(node, upid, seen, vzdump.LOG_CHUNK))
            except RuntimeError as exc:
                if _http_code(exc) is None:
                    raise
                lines = []
            lines = [line for line in lines if int(line.get("n") or 0) > seen and line.get("t") != "no content"]
            for line in lines:
                seen = int(line["n"])
                text = str(line.get("t") or "")
                log.feed(text)
                if seen > copy.log_line:  # not written twice after a restart
                    _journal(ctx, text)
            if len(lines) < vzdump.LOG_CHUNK:
                break
        if log.waiting != waiting:
            waiting = log.waiting
            if seen > copy.log_line:
                ctx.log(step="copy", message=LOCK_WAIT if waiting else LOCK_GOT)
        copy.log_line = max(copy.log_line, seen)
        copy.file_name = log.file_name or copy.file_name
        copy.unfinished = log.unfinished or copy.unfinished
        if copy.is_vm:
            copy.percent, copy.speed = log.percent, log.speed
        if task.get("status") == "stopped":
            ctx.db.commit()
            return str(task.get("exitstatus") or ""), log
        if time.monotonic() - checked >= DISK_CHECK_SECONDS:
            checked = time.monotonic()
            try:
                state = disk_state(ctx)
            except DirectFailure:
                state = None  # the agent restarts: the copy does not need it
            if state is not None and not state["mounted"]:
                raise CopyFailure("copy_disk_unavailable", DISK_UNAVAILABLE)
            if state is not None:
                now_written = max(0, int((state.get("usage") or {}).get("used_bytes") or 0) - (copy.used_before or 0))
                if not copy.is_vm and checked > written_at and now_written > written:
                    copy.speed = f"{(now_written - written) / (checked - written_at) / 1024**2:.1f} MiB/s"
                written, written_at = now_written, checked
                copy.written_bytes = now_written
        _progress(ctx, copy)
        checkpoint(ctx)
        time.sleep(POLL_SECONDS)


def _journal(ctx: RunContext, text: str) -> None:
    line = vzdump.journal_line(text)
    if line:
        ctx.log(step="vzdump", message=line, **({"stream": "stderr"} if line.startswith("ERROR") else {}))


def _conclude(ctx: RunContext, copy: DirectCopy, exitstatus: str, log: vzdump.TaskLog) -> None:
    """The task is over: is the copy there, and if not, what stops the run."""
    if vzdump.is_success(exitstatus) and copy.file_name:
        try:
            size = _backup_size(ctx, copy.file_name)
        except ProxmoxGone:
            copy.clean_pending = True
            _fail(ctx, copy, "unreachable", PROXMOX_UNREACHABLE)
            raise CopyFailure("copy_proxmox_unreachable", PROXMOX_UNREACHABLE) from None
        if size > 0:
            copy.status, copy.size_bytes, copy.written_bytes = "done", size, size
            copy.finished_at = datetime.utcnow()
            seconds = int((copy.finished_at - (copy.started_at or copy.finished_at)).total_seconds())
            _progress(ctx, copy)
            ctx.log(step="copy", message=COPIED.format(guest=copy.guest, size=size, seconds=seconds))
            return
    copy.clean_pending = True
    if _host_restarted(copy):
        _fail(ctx, copy, "host_restarted", "the Proxmox host restarted")
        _show_lock(ctx, copy, patience=0)
        raise CopyFailure("copy_host_restarted", HOST_RESTARTED.format(guest=copy.guest))
    if log.disk_full:
        code, reason = "disk_full", "no space left on the disk"
    elif vzdump.is_success(exitstatus):
        code, reason = "no_file", "the task ended well but its file is missing or empty"
    else:
        reason = "; ".join(log.errors[:2]) or exitstatus or "unknown reason"
        code = next((found for text in (*log.errors, exitstatus) if (found := vzdump.cause(text)) != "copy_failed"), "copy_failed")
    if code == "guest_missing" and _is_gone(copy):  # deleted while vzdump started
        copy.log_pending = True
        _skip_gone(ctx, copy)
        clean(ctx.db, ctx.disk, copy, ctx.log)
        return
    # Unmounted by someone? Then the run stops here. Pulled out: RunInterrupted,
    # while the copy is still open, so that `_stop` says all there is to say.
    try:
        state = disk_state(ctx)
    except DirectFailure:
        state = None
    _fail(ctx, copy, code, reason)
    _show_lock(ctx, copy)
    if state is not None and not state["mounted"]:
        raise CopyFailure("copy_disk_unavailable", DISK_UNAVAILABLE)
    clean(ctx.db, ctx.disk, copy, ctx.log)
    if code == "disk_full":
        raise CopyFailure("copy_disk_full", DISK_FULL.format(guest=copy.guest))


def _backup_size(ctx: RunContext, file_name: str) -> int:
    client, node, storage_id = _client(), _node(), str(ctx.disk.direct.storage_id)
    try:
        items = _ask(lambda: client.list_backups(node, storage_id))
    except RuntimeError as exc:
        logger.warning("Backups of %s not listed (%s)", storage_id, exc)
        return 0
    return next((int(item.get("size") or 0) for item in items if item.get("volid") == f"{storage_id}:backup/{file_name}"), 0)


def _host_restarted(copy: DirectCopy) -> bool:
    """The host started after the task did: the task died with it."""
    try:
        uptime = int(_client().node_status(_node()).get("uptime") or 0)
    except Exception:  # noqa: BLE001 - cannot tell
        return False
    return uptime > 0 and time.time() - uptime > vzdump.started_at(str(copy.upid)) > 0


def _fail(ctx: RunContext, copy: DirectCopy, code: str, reason: str) -> None:
    copy.status, copy.code, copy.reason = "failed", code, reason[:1000]
    copy.finished_at = datetime.utcnow()
    copy.log_pending = copy.upid is not None
    ctx.run.failed_groups = [*(ctx.run.failed_groups or []), {"group": copy.guest, "reason": copy.reason, "code": code}]
    _progress(ctx, copy)
    ctx.log(step="copy", message=FAILED.format(guest=copy.guest, code=code, reason=copy.reason), stream="stderr")


# --- stopping ---------------------------------------------------------------------------------------


def _stop(ctx: RunContext, copy: DirectCopy, why: Exception) -> None:
    """The run ends while a task runs: stop it, wait for its real end, tidy up."""
    exitstatus = _stop_task(copy)
    copy.finished_at = datetime.utcnow()
    if not ctx.run.interrupted and vzdump.is_success(exitstatus) and copy.file_name:
        # It ended by itself just before: this backup is complete, and kept.
        try:
            copy.size_bytes = _backup_size(ctx, copy.file_name)
        except ProxmoxGone:
            copy.size_bytes = 0
        if copy.size_bytes:
            copy.status, copy.written_bytes = "done", copy.size_bytes
            _progress(ctx, copy)
            return
    copy.clean_pending = True
    if isinstance(why, CopyFailure):
        _fail(ctx, copy, "stopped", str(why.detail))
    else:
        copy.status = "cancelled" if isinstance(why, run_control.RunCancelled) else "interrupted"
        copy.log_pending = True
        _progress(ctx, copy)
    if exitstatus is not None:
        _show_lock(ctx, copy)
    if not ctx.run.interrupted:  # else the disk is gone: at its next mount
        clean(ctx.db, ctx.disk, copy, ctx.log)


def _stop_task(copy: DirectCopy) -> str | None:
    """Its exit status once Proxmox says the task is over, else None."""
    client, node, upid = _client(), _node(), str(copy.upid)
    deadline = time.monotonic() + STOP_PATIENCE
    asked = float("-inf")
    while time.monotonic() < deadline:
        try:
            if time.monotonic() - asked > 60:
                asked = time.monotonic()
                client.stop_task(node, upid)
            task = client.task_status(node, upid)
            if task.get("status") == "stopped":
                return str(task.get("exitstatus") or "")
        except Exception as exc:  # noqa: BLE001 - asked again until the deadline
            logger.info("vzdump task %s not stopped yet (%s)", upid, type(exc).__name__)
        time.sleep(POLL_SECONDS)
    return None


def _show_lock(ctx: RunContext, copy: DirectCopy, *, patience: float | None = None) -> None:
    """Proxmox unlocks the machine at the end of its task. If it did not, PBO
    shows the command and touches nothing."""
    client, node = _client(), _node()
    deadline = time.monotonic() + (LOCK_PATIENCE if patience is None else patience)
    while True:
        try:
            if client.guest_config(node, "qemu" if copy.is_vm else "lxc", copy.vmid).get("lock") != "backup":
                return
            if client.list_tasks(node, source="active", typefilter="vzdump", vmid=copy.vmid):
                return  # locked by a backup that is running
        except Exception:  # noqa: BLE001 - cannot tell
            return
        if time.monotonic() >= deadline:
            break
        time.sleep(POLL_SECONDS)
    command = f"{'qm' if copy.is_vm else 'pct'} unlock {copy.vmid}"
    # An interrupted run only takes the lines of its interruption.
    ctx.db.refresh(ctx.run, attribute_names=["interrupted"])
    step = "disk_pulled" if ctx.run.interrupted else "copy"
    ctx.log(step=step, message=GUEST_LOCKED.format(guest=copy.guest, command=command), stream="stderr")


def interrupt(db: Session, disk: ExternalDisk) -> None:
    """The disk was pulled out: its run ends now, and the task too, since a VM may
    be slowed down or blocked while vzdump waits for the disk."""
    from app.services.external_backups import INTERRUPTION_MESSAGES, _apply_interruption, append_external_backup_run_log
    from app.services.run_log import run_kind

    run = db.scalar(select(ExternalBackupRun).where(ExternalBackupRun.disk_id == disk.id, ExternalBackupRun.status.in_(ACTIVE_RUN)).limit(1))
    if run is None or run_kind(run, disk) == "eject" or run.interrupted:
        return
    from app.services.guest_restores import row_of

    copies = copies_of(db, run.id)
    restoring = row_of(db, run.id) if run.restore else None
    if restoring is not None:
        stage = "after_restore" if restoring.status == "done" else "during_restore"
    else:
        stage = "during_verify" if run.verify_only else "after_copy" if copies and all(copy.status in FINAL for copy in copies) else "during_copy"
    append_external_backup_run_log(db, run.id, step="disk_pulled", message=INTERRUPTION_MESSAGES[stage], stream="stderr")
    db.refresh(run)
    run.interrupted = stage
    _apply_interruption(run)
    db.commit()
    for copy in [*copies, *([restoring] if restoring is not None else [])]:
        if copy.status == "running" and copy.upid:
            try:
                _client().stop_task(_node(), copy.upid)
            except Exception as exc:  # noqa: BLE001 - the thread of the run asks again
                logger.warning("Proxmox task %s not stopped yet (%s)", copy.upid, type(exc).__name__)


# --- unfinished files ---------------------------------------------------------------------------------


def clean(db: Session, disk: ExternalDisk, copy: DirectCopy, log: Callable[..., Any] | None = None) -> None:
    """Asks the agent to remove what this very task left unfinished. Not now
    (task alive, disk gone, agent silent): `clean_pending` stays for later."""
    row = disk.direct
    if row is None or copy.upid is None or copy.partuuid != row.partuuid or copy.status == "done":
        copy.clean_pending = False  # nothing was written, or the disk was prepared again
        db.commit()
        return
    removed = None
    try:
        if _is_over(copy):
            names = copy.unfinished or _names_from_log(copy)
            # Nobody will look for the reason of a cancellation; the log of a
            # failure stays until the next good backup (`clean_logs`).
            forget = copy.log_pending and copy.status in {"cancelled", "skipped"}
            names = [*names, *(_logs(names) if forget else [])]
            removed = _remove(disk, copy, names) if names else []
            copy.log_pending = copy.log_pending and not forget
    except (DirectFailure, ProxmoxGone, RuntimeError, httpx.HTTPError) as exc:
        logger.info("Unfinished file of %s kept for now (%s)", copy.guest, getattr(exc, "code", type(exc).__name__))
    copy.clean_pending = removed is None
    db.commit()
    if removed is None and log:
        log(step="copy", message=FILE_KEPT.format(guest=copy.guest))
    for name in removed or []:
        logger.info("Unfinished file removed from disk %s: %s", disk.id, name)
        if log:
            log(step="copy", message=(LOG_REMOVED if name.endswith(".log") else FILE_REMOVED).format(file=name))


def _logs(names: list[str]) -> list[str]:
    """vzdump leaves `<stem>.log` next to what it did not finish."""
    return [f"{name.removesuffix('.tmp')}.log" for name in names if name.endswith(".tmp")]


def clean_logs(ctx: RunContext, fresh: DirectCopy) -> None:
    """The machine has a good backup again: the logs that explained its earlier
    failures on this disk go, by their exact names. Never a failure."""
    older = select(DirectCopy).where(
        DirectCopy.disk_id == fresh.disk_id,
        DirectCopy.partuuid == fresh.partuuid,
        DirectCopy.guest == fresh.guest,
        DirectCopy.log_pending.is_(True),
        DirectCopy.upid.is_not(None),
        DirectCopy.id < fresh.id,
    )
    for copy in list(ctx.db.scalars(older)):
        names = _logs(copy.unfinished or [])
        try:
            removed = _remove(ctx.disk, copy, names) if names and _is_over(copy) else []
        except (DirectFailure, ProxmoxGone, RuntimeError, httpx.HTTPError) as exc:
            logger.info("Log of %s kept for now (%s)", copy.guest, getattr(exc, "code", type(exc).__name__))
            continue
        copy.log_pending = False
        ctx.db.commit()
        for name in removed:
            ctx.log(step="cleanup", message=LOG_REMOVED.format(file=name))


def _is_over(copy: DirectCopy) -> bool:
    try:
        return _client().task_status(_node(), str(copy.upid)).get("status") == "stopped"
    except RuntimeError as exc:
        if is_silence(exc):
            raise
        return True  # Proxmox forgot this old task; the agent still checks its process


def _names_from_log(copy: DirectCopy) -> list[str]:
    client, node = _client(), _node()
    log = vzdump.TaskLog(copy.vmid, copy.is_vm)
    start = 0
    while True:
        lines = client.task_log(node, str(copy.upid), start, vzdump.LOG_CHUNK)
        for line in lines:
            log.feed(str(line.get("t") or ""))
        start += len(lines)
        if len(lines) < vzdump.LOG_CHUNK:
            return log.unfinished


def _remove(disk: ExternalDisk, copy: DirectCopy, names: list[str]) -> list[str]:
    for attempt in range(CLEAN_ATTEMPTS):
        try:
            return direct_disks.clean_dump(disk, str(copy.upid), names)
        except DirectFailure as exc:
            # The process, or a child of it, takes a moment to go.
            if exc.code not in {"task_running", "disk_in_use", "disk_busy"} or attempt == CLEAN_ATTEMPTS - 1:
                raise
        time.sleep(POLL_SECONDS)
    return []


def clean_leftovers(db: Session, disk: ExternalDisk) -> None:
    """What earlier runs could not clean, once the disk is mounted. Also the
    copies a stop of PBO left "running" while their run was already over. A run
    whose thread still tidies up is left alone (`run_control.is_executing`)."""
    active = select(ExternalBackupRun.id).where(ExternalBackupRun.status.in_(ACTIVE_RUN))
    leftovers = db.scalars(
        select(DirectCopy).where(
            DirectCopy.disk_id == disk.id,
            or_(DirectCopy.clean_pending.is_(True), DirectCopy.status == "running"),
            or_(DirectCopy.run_id.is_(None), DirectCopy.run_id.not_in(active)),
        )
    )
    for copy in list(leftovers):
        if run_control.is_executing(copy.run_id):
            continue
        db.refresh(copy)
        if copy.status == "running":
            copy.status = "interrupted"
        clean(db, disk, copy)


# --- after a restart of PBO ------------------------------------------------------------------------------


def resume_runs(session_factory: Callable[[], Session], kinds: frozenset[str] = frozenset({"backup", "verify", "restore"})) -> list[int]:
    """The runs a stop of PBO left unfinished go on: their tasks still run in
    Proxmox. Called once, when the app starts."""
    from app.services.external_backups import execute_external_backup_run
    from app.services.run_log import run_kind

    with session_factory() as db:
        runs = [
            run.id
            for run in db.scalars(select(ExternalBackupRun).where(ExternalBackupRun.status.in_(ACTIVE_RUN)))
            if run_kind(run, db.get(ExternalDisk, run.disk_id) if run.disk_id else None) in kinds
        ]
    for run_id in runs:
        _spawn(execute_external_backup_run, run_id)
    return runs


def _spawn(target: Callable[[int], None], run_id: int) -> None:
    threading.Thread(target=target, args=(run_id,), name=f"backup-run-{run_id}", daemon=True).start()
