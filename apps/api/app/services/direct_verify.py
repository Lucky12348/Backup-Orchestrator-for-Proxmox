"""BACKUP_MODE=direct: reading the backups back from the disk.

The host agent does the reading (apps/agent/src/agent/verify_dump.py): the first
one of a backup computes its SHA-256 and tests the whole archive, which proves it
is complete and readable; the next ones compare the checksum, which also proves
that nothing changed since. The result is kept here (`direct_copies`) and next to
the backup, in `<backup>.sha256`.

Results: ok | damaged | read_error (the disk does not give the data back) |
unverified (nothing is known: interruption, missing program, file changed). An
interruption is never damage. A damaged backup is never deleted by PBO alone.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import DirectCopy, ExternalDisk, GuestRestore
from app.services import direct_backup, direct_contents, direct_disks, run_control
from app.services.direct_backup import CopyFailure
from app.services.direct_disks import DirectFailure
from app.services.engines.base import RunContext

logger = logging.getLogger(__name__)

# The reading starts again after a restart of the agent, this many times.
MAX_STARTS = 3
MIB = 1024**2

# Journal lines, coded in run_log.PBO_MESSAGES.
START_ONE = "Reading {guest} back from the disk ({n}/{total}): {file}"
OK = "Backup of {guest} read back, good: {size} bytes in {seconds} s."
DAMAGED = "Damaged backup: {file} ({guest}), {code}."
READ_ERROR = "The disk could not read {file} ({guest}) back: input/output error."
NOT_VERIFIED = "Warning: {file} ({guest}) was not verified ({code}), nothing is known about it."
TOOL_MISSING = "Warning: the VMs or containers cannot be verified: `{tool}` is missing. On the Proxmox host, run: {command}"
FOREIGN = "{count} backup(s) not made by PBO are on the disk: they are not verified."
NOTHING = "There is no backup made by PBO to verify on this disk."
RESULT = "Verification completed: {ok} good backup(s) out of {total}."
BAD_COPIES = "The verification found {count} backup(s) that cannot be used: {guests}."


# Why nothing is known about a backup; anything else is "tool_failed".
UNKNOWN_CODES = (
    "file_changed", "test_interrupted", "tool_failed", "tool_missing", "file_missing", "disk_gone", "host_agent_unreachable", "verify_busy",
)  # fmt: skip
# What says that the disk, not the backup, is the problem.
_DISK_CODES = {"disk_absent", "volume_missing", "mount_not_visible", "mountpoint_unsafe", "disk_gone"}


def verify_copied(ctx: RunContext) -> None:
    """The machines this run copied, once each. A bad one fails the run at its
    end: the others are still verified, and the next steps still run."""
    _verify(ctx, [copy for copy in direct_backup.copies_of(ctx.db, ctx.run.id) if copy.status == "done"])


def verify_disk(ctx: RunContext) -> str:
    """Every backup PBO made on this disk, also the ones made before the
    verification existed."""
    direct_contents.read_contents(ctx.db, ctx.disk)
    ctx.db.commit()
    foreign = sum(int(item.get("foreign") or 0) for item in (ctx.disk.contents_cache or {}).get("items") or [])
    if foreign:
        ctx.log(step="verify", message=FOREIGN.format(count=foreign))
    copies = direct_contents.own_copies(ctx.db, ctx.disk)
    if not copies:
        return NOTHING
    _verify(ctx, copies)
    if all(_done(ctx, copy) and copy.verify_result != "unverified" for copy in copies):
        from app.services.disk_guards import clear_verify_recommended

        clear_verify_recommended(ctx.disk)
        ctx.db.commit()
    return RESULT.format(ok=sum(copy.verify_result == "ok" for copy in copies), total=len(copies))


def read_one(ctx: RunContext, copy: DirectCopy | GuestRestore) -> None:
    """Before a restore. A `GuestRestore` stands for a backup PBO did not make."""
    _verify(ctx, [copy])


def _done(ctx: RunContext, copy: DirectCopy) -> bool:
    """Already read by this run: PBO restarted meanwhile."""
    return copy.verified_at is not None and copy.verified_at >= ctx.run.started_at


def _verify(ctx: RunContext, copies: list[DirectCopy]) -> None:
    total = sum(copy.size_bytes or 0 for copy in copies)
    before = 0
    tools: set[str] = set()
    for position, copy in enumerate(copies, 1):
        if not _done(ctx, copy):
            ctx.log(step="verify", message=START_ONE.format(guest=copy.guest, n=position, total=len(copies), file=copy.file_name))
            started = time.monotonic()
            answer = _read(ctx, copy, before, total)
            _record(ctx, copy, answer, int(time.monotonic() - started), tools)
        before += copy.size_bytes or 0
    _clear_progress(ctx)
    direct_contents.read_again(ctx.db, ctx.disk)
    bad = [copy.guest for copy in copies if copy.is_damaged]
    if bad:
        ctx.failure = CopyFailure("copy_damaged", BAD_COPIES.format(count=len(bad), guests=", ".join(dict.fromkeys(bad))))


def _read(ctx: RunContext, copy: DirectCopy, before: int, total: int) -> dict[str, Any]:
    """Follows the agent until it has a result. The same request starts the
    reading, gives its progress, and finds it again after a restart of PBO."""
    from app.services.external_backups import RunInterrupted

    starts: set[Any] = set()
    attempt = 1
    silent_since: float | None = None
    last: tuple[float, int] | None = None
    while True:
        job = f"run-{ctx.run.id}-{copy.id}-{attempt}"
        try:
            direct_backup.checkpoint(ctx)
        except (RunInterrupted, run_control.RunCancelled):
            _cancel(ctx.disk, job)
            raise
        try:
            answer = direct_disks.verify_backup(ctx.disk, job, str(copy.file_name), copy.sha256)
            silent_since = None
        except DirectFailure as exc:
            if exc.code in _DISK_CODES:
                return _disk_gone(ctx)
            if exc.code not in {"host_agent_unreachable", "verify_busy"}:
                return {"result": "unverified", "code": exc.code, **exc.params}
            silent_since = silent_since or time.monotonic()
            if time.monotonic() - silent_since >= direct_backup.AGENT_PATIENCE:
                return {"result": "unverified", "code": exc.code}
            time.sleep(direct_backup.POLL_SECONDS)
            continue
        starts.add(answer.get("started"))
        if answer["status"] == "running":
            last = _progress(ctx, copy, answer, before, total, last)
            if len(starts) > MAX_STARTS:
                _cancel(ctx.disk, job)
                return {"result": "unverified", "code": "test_interrupted"}
            time.sleep(direct_backup.POLL_SECONDS)
            continue
        if answer.get("code") == "disk_gone":
            return _disk_gone(ctx)
        if answer["status"] == "cancelled" or answer.get("code") == "test_interrupted":
            # The agent was stopping, or something killed the program: once more.
            if attempt < MAX_STARTS:
                attempt += 1
                continue
            return {"result": "unverified", "code": "test_interrupted"}
        return answer


def _disk_gone(ctx: RunContext) -> dict[str, Any]:
    """Pulled out: the run is interrupted here. Else someone unmounted the disk."""
    try:
        state = direct_backup.disk_state(ctx)
    except DirectFailure:
        return {"result": "unverified", "code": "disk_gone"}
    if state["mounted"] and state["volume_found"]:
        return {"result": "unverified", "code": "disk_gone"}
    raise CopyFailure("copy_disk_unavailable", direct_backup.DISK_UNAVAILABLE)


def _cancel(disk: ExternalDisk, job: str) -> None:
    try:
        direct_disks.cancel_verify(disk, job)
    except DirectFailure as exc:
        logger.info("Verification %s not cancelled (%s)", job, exc.code)


def _progress(
    ctx: RunContext, copy: DirectCopy, answer: dict[str, Any], before: int, total: int, last: tuple[float, int] | None
) -> tuple[float, int]:
    now, read, run = time.monotonic(), int(answer.get("bytes") or 0), ctx.run
    size = int(answer.get("total") or copy.size_bytes or 0)
    copy.written_bytes = read
    copy.percent = round(100 * read / size, 1) if size else None
    if last and now > last[0] and read > last[1]:
        copy.speed = f"{(read - last[1]) / (now - last[0]) / MIB:.1f} MiB/s"
    run.current_group, run.current_speed = copy.guest, copy.speed
    if run.verify_only or run.restore:
        run.progress_percent = round(100 * (before + read) / total, 1) if total else None
        run.downloaded_bytes = before + read
    run.last_progress_at = datetime.utcnow()
    ctx.db.commit()
    return now, read


def _clear_progress(ctx: RunContext) -> None:
    ctx.run.current_speed = None
    ctx.db.commit()


def _record(ctx: RunContext, copy: DirectCopy, answer: dict[str, Any], seconds: int, tools: set[str]) -> None:
    result, code = str(answer.get("result") or "unverified"), answer.get("code")
    if result == "unverified" and code not in UNKNOWN_CODES:
        logger.warning("Verification of %s: %s", copy.file_name, code)
        code = "tool_failed"
    if result != "unverified" or not copy.is_damaged:  # known as damaged: an interruption changes nothing
        copy.verify_result = result
        copy.verify_code = str(code)[:64] if code else None
    copy.verified_at = datetime.utcnow()
    if result == "ok" and copy.sha256 is None:
        copy.sha256 = answer.get("sha256")
    copy.written_bytes, copy.percent, copy.speed = copy.size_bytes, None, None
    ctx.db.commit()
    names = {"file": copy.file_name, "guest": copy.guest}
    if result == "ok":
        ctx.log(step="verify", message=OK.format(guest=copy.guest, size=copy.size_bytes or 0, seconds=seconds))
    elif result == "read_error":
        ctx.log(step="verify", message=READ_ERROR.format(**names), stream="stderr")
    elif result == "damaged":
        ctx.log(step="verify", message=DAMAGED.format(**names, code=code), stream="stderr")
    else:
        if code == "tool_missing" and answer.get("tool") not in tools:
            tools.add(str(answer.get("tool")))
            command = f"apt-get install {answer.get('package')}"
            ctx.log(step="verify", message=TOOL_MISSING.format(tool=answer.get("tool"), command=command))
        ctx.log(step="verify", message=NOT_VERIFIED.format(**names, code=code))


# --- damaged backups ---------------------------------------------------------------------


def delete_damaged(db: Session, disk: ExternalDisk, copy_id: int) -> None:
    """The operator deletes one damaged backup, after a confirmation."""
    from app.services import direct_retention
    from app.services.external_backups import _external_backup_run_lock, assert_no_active_external_backup

    with _external_backup_run_lock:
        assert_no_active_external_backup(db)
        copy = db.scalar(select(DirectCopy).where(DirectCopy.id == copy_id, DirectCopy.disk_id == disk.id))
        if copy is None or copy.removed_at is not None or copy.file_name is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"code": "copy_not_found", "message": "This backup is not on the disk."})
        if not copy.is_damaged:
            raise DirectFailure("copy_not_damaged", "Only a damaged backup can be deleted here.")
        if disk.direct is None or not disk.direct.mounted:
            raise DirectFailure("disk_not_mounted", "The disk is not mounted.")
        problem = direct_retention.delete(db, disk, copy, newer=None)
        if problem:
            raise DirectFailure("copy_protected" if problem == "protected" else "copy_not_deleted", problem)
        direct_contents.read_again(db, disk)
