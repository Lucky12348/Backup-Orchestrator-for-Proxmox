"""BACKUP_MODE=direct: the life of a disk kept on the Proxmox host.

prepare -> mount -> eject, each one an operation that runs in a thread and is
followed on the disk itself (`DirectDisk.operation`, published over SSE). The
host agent does the work (apps/agent/src/agent/direct_disk.py) and holds every
guard about the disk; this module holds the keys, the Proxmox storage
(direct_storage.py) and the state.

Rules:

* the key PBO generates is stored, encrypted, BEFORE the disk is written, and the
  previous one stays until the new preparation is finished;
* the recovery key is generated in the browser, crosses this process once and is
  never stored; if it may be lost on the way, the disk asks for a new one;
* no key in a log, an error, the history or an answer;
* the storage is disabled before the disk is unmounted, enabled once mounted.

An interrupted app resumes what can be resumed at start (`reconcile`).
"""

from __future__ import annotations

import asyncio
import logging
import re
import secrets
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import SecretDecryptionError, decrypt_value, encrypt_value
from app.db.session import SessionLocal
from app.models import ActivityEvent, BackupRunStatus, DirectDisk, ExternalBackupRun, ExternalDisk
from app.services import direct_storage, disk_events, notifications, update_gate
from app.services.direct_storage import StorageError
from app.services.host_agent import HostAgentError, get_host_agent_client

logger = logging.getLogger(__name__)

CAPABILITY = "direct-disk"
CLEAN_CAPABILITY = "direct-disk-clean-dump"
VERIFY_CAPABILITY = "direct-disk-verify"
MOUNT_ROOT = "/mnt/pbo"
WATCH_INTERVAL_SECONDS = 30.0
POLL_SECONDS = 1.0
# The agent may restart (update) during a long operation.
MAX_MISSED_POLLS = 60
# 8 groups of 5 characters, no I L O U: 200 random bits, easy to copy by hand.
RECOVERY_KEY = re.compile(r"[0-9A-HJKMNP-TV-Z]{5}(?:-[0-9A-HJKMNP-TV-Z]{5}){7}")

_lock = threading.Lock()
_running: set[int] = set()


class DirectFailure(HTTPException):
    """Coded refusal or failure, translated by the UI (`t.direct.errors`)."""

    def __init__(self, code: str, message: str, *, status_code: int = status.HTTP_409_CONFLICT, **params: Any) -> None:
        self.code = code
        self.message = message
        self.params = params
        super().__init__(status_code=status_code, detail={"code": code, "message": message, "params": params})

    def __str__(self) -> str:
        return self.message


# --- the host agent -------------------------------------------------------------------
def _agent(path: str, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        return get_host_agent_client().post(f"/direct-disk/{path}", payload).payload
    except HostAgentError as exc:
        code = exc.payload.get("error_code")
        if code:
            raise DirectFailure(str(code), str(exc.payload.get("message") or code), **_params(exc.payload.get("params"))) from None
        if exc.status_code is None:
            raise DirectFailure("host_agent_unreachable", "The host agent does not answer.", status_code=status.HTTP_502_BAD_GATEWAY) from None
        if exc.status_code in {403, 404, 405}:
            raise DirectFailure("host_agent_outdated", "The host agent is too old: update it.") from None
        raise DirectFailure("agent_failed", f"The host agent answered HTTP {exc.status_code}.", status_code=status.HTTP_502_BAD_GATEWAY) from None


def _params(params: Any) -> dict[str, Any]:
    reserved = {"code", "message", "status_code", "self"}
    return {str(key): value for key, value in params.items() if key not in reserved} if isinstance(params, dict) else {}


def _volume(fields: dict[str, Any]) -> dict[str, str]:
    return {name: fields[name] for name in ("partuuid", "fs_uuid", "luks_uuid") if fields.get(name)}


def _active(row: DirectDisk | None) -> dict[str, Any] | None:
    if row is None or row.prepared_at is None:
        return None
    return {"partuuid": row.partuuid, "fs_uuid": row.fs_uuid, "luks_uuid": row.luks_uuid, "key_encrypted": row.key_encrypted}


def _with_key(fields: dict[str, Any]) -> dict[str, Any]:
    if not fields.get("key_encrypted"):
        return {"volume": _volume(fields)}
    try:
        return {"volume": _volume(fields), "key": decrypt_value(fields["key_encrypted"])}
    except SecretDecryptionError:
        raise DirectFailure("key_unreadable", "The key of this disk cannot be read: AUTH_SECRET_KEY changed.") from None


def _state(disk: ExternalDisk, fields: dict[str, Any] | None, *, describe: bool = False) -> dict[str, Any]:
    payload: dict[str, Any] = {"serial": disk.serial_number, "describe": describe}
    if fields:
        payload["volume"] = _volume(fields)
    return _agent("state", payload)


def host_state(disk: ExternalDisk) -> dict[str, Any]:
    """The prepared disk as the host sees it now."""
    return _state(disk, _active(disk.direct))


def clean_dump(disk: ExternalDisk, upid: str, names: list[str]) -> list[str]:
    """Removes what one vzdump task left unfinished on the disk; the names removed."""
    fields = _active(disk.direct) or {}
    return list(_agent("clean-dump", {"serial": disk.serial_number, "volume": _volume(fields), "upid": upid, "names": names}).get("removed") or [])


def verify_backup(disk: ExternalDisk, job: str, name: str, sha256: str | None) -> dict[str, Any]:
    """Starts reading a backup back, or says where this `job` is."""
    fields = _active(disk.direct) or {}
    payload = {"serial": disk.serial_number, "volume": _volume(fields), "job": job, "name": name, "sha256": sha256}
    return _agent("verify", payload)


def cancel_verify(disk: ExternalDisk, job: str) -> None:
    _agent("verify-cancel", {"job": job})


# --- operations -----------------------------------------------------------------------
def _now() -> str:
    return datetime.utcnow().isoformat(timespec="seconds") + "Z"


def _publish(db: Session, disk: ExternalDisk) -> None:
    db.commit()
    db.refresh(disk)
    disk_events.publish_report_events([], [], [disk])


def is_running(disk_id: int) -> bool:
    with _lock:
        return disk_id in _running


def _begin(db: Session, disk: ExternalDisk, kind: str) -> DirectDisk:
    """One operation at a time per disk. Every `_begin` ends with `_end`."""
    with _lock:
        if disk.id in _running:
            raise DirectFailure("disk_busy", "Another operation is running on this disk.")
        _running.add(disk.id)
    try:
        if disk.direct is None:
            disk.direct = DirectDisk(mounted=False, volume_missing=False, storage_enabled=False)
        disk.direct.operation = {"kind": kind, "status": "running", "step": "check", "started_at": _now()}
        _publish(db, disk)
        return disk.direct
    except BaseException:
        _end(disk.id)
        raise


def _end(disk_id: int) -> None:
    with _lock:
        _running.discard(disk_id)


@contextmanager
def _asked(db: Session, disk: ExternalDisk, kind: str) -> Iterator[DirectDisk]:
    """An operation the operator asks for. The block does what can be refused at
    once: a refusal leaves no trace on the disk, else the thread starts."""
    update_gate.assert_open(db)
    before = disk.direct.operation if disk.direct is not None else None
    row = _begin(db, disk, kind)
    try:
        yield row
    except BaseException:
        row.operation = before
        try:
            _publish(db, disk)
        finally:
            _end(disk.id)
        raise
    _spawn(_work, disk.id, False)


def _step(db: Session, disk: ExternalDisk, name: str) -> None:
    operation = disk.direct.operation or {}
    if operation.get("step") != name:
        disk.direct.operation = {**operation, "step": name}
        _publish(db, disk)


def _close(db: Session, disk: ExternalDisk, failure: DirectFailure | None = None) -> None:
    outcome: dict[str, Any] = {"status": "done"}
    if failure is not None:
        outcome = {"status": "failed", "code": failure.code, "message": failure.message, "params": failure.params}
    disk.direct.operation = {**(disk.direct.operation or {}), **outcome, "finished_at": _now()}
    _publish(db, disk)


def _spawn(target: Callable[[int, bool], None], disk_id: int, resumed: bool) -> None:
    threading.Thread(target=target, args=(disk_id, resumed), name=f"direct-disk-{disk_id}", daemon=True).start()


def _work(disk_id: int, resumed: bool = False) -> None:
    """The thread of an operation, from its `_begin` to its `_end`."""
    try:
        with SessionLocal() as db:
            disk = db.get(ExternalDisk, disk_id)
            if disk is None or disk.direct is None:
                return
            kind = (disk.direct.operation or {}).get("kind")
            try:
                WORK[kind](db, disk, resumed)
            except DirectFailure as exc:
                logger.warning("Direct disk %s: %s failed (%s): %s", disk_id, kind, exc.code, exc.message)
                db.rollback()
                _close(db, disk, exc)
            except Exception as exc:  # noqa: BLE001 - only the type: this text was not checked for secrets
                logger.error("Direct disk %s: %s failed (%s)", disk_id, kind, type(exc).__name__)
                db.rollback()
                _close(db, disk, DirectFailure("unexpected", f"Unexpected error ({type(exc).__name__})."))
            else:
                _close(db, disk)
    finally:
        _end(disk_id)


def _follow(db: Session, disk: ExternalDisk, kind: str, fields: dict[str, Any] | None) -> tuple[dict[str, Any], dict[str, Any]]:
    """Waits for the agent's operation; (its result, the state after it)."""
    missed = 0
    while True:
        try:
            state = _state(disk, fields)
        except DirectFailure as exc:
            missed += 1
            if exc.code != "host_agent_unreachable" or missed > MAX_MISSED_POLLS:
                raise
            time.sleep(POLL_SECONDS)
            continue
        missed = 0
        operation = state.get("operation") or {}
        if operation.get("kind") != kind or operation.get("status") == "interrupted":
            raise DirectFailure("interrupted", "The operation was interrupted: start it again, it resumes where it stopped.")
        if operation["status"] == "running":
            _step(db, disk, str(operation.get("step") or "check"))
            time.sleep(POLL_SECONDS)
            continue
        if operation["status"] == "failed":
            raise DirectFailure(str(operation.get("error_code")), str(operation.get("message")), **_params(operation.get("params")))
        db.refresh(disk.direct)
        return operation.get("result") or {}, state


def _start(path: str, payload: dict[str, Any]) -> None:
    """Starts an agent operation, or joins it if it is already running (the app
    restarted). Only for what can be repeated safely."""
    try:
        _agent(path, payload)
    except DirectFailure as exc:
        if not (exc.code == "disk_busy" and exc.params.get("kind") == path):
            raise


# --- what the operator asks -------------------------------------------------------------
def _require_usable(db: Session, disk: ExternalDisk) -> None:
    from app.services.disk_guards import active_run_for

    if disk_events.is_ejected(disk):
        raise DirectFailure("disk_ejected", "The disk was ejected: reactivate it, or unplug it and plug it back in.")
    if not disk.connected:
        raise DirectFailure("disk_not_connected", "The disk is not plugged in.")
    if reason := disk_events.reject_reason(disk):
        raise DirectFailure(f"disk_{reason}", "This disk cannot be used for backups.", size_gb=disk.capacity_gb, min_size_gb=disk_events.min_disk_size_gib())
    if active_run_for(db, disk.id) is not None:
        raise DirectFailure("run_active", "A run is using this disk.")


def _require_prepared(disk: ExternalDisk) -> DirectDisk:
    row = disk.direct
    if row is None or row.state == "unprepared":
        raise DirectFailure("disk_not_prepared", "The disk is not prepared.")
    return row


def _check_recovery_key(value: str | None) -> None:
    if not value or not RECOVERY_KEY.fullmatch(value):
        raise DirectFailure("recovery_key_invalid", "The recovery key does not have the expected format.", status_code=status.HTTP_400_BAD_REQUEST)


def inspect(disk: ExternalDisk) -> dict[str, Any]:
    """What the disk holds and why it may be refused, read on the host now."""
    row = disk.direct
    pending = row.pending if row is not None else None
    state = _state(disk, pending or _active(row), describe=True)
    return {
        "present": state["present"],
        "device": state["device"],
        "size_bytes": state["size_bytes"],
        "refusals": state.get("refusals") or [],
        "content": state.get("content"),
        "cryptsetup": state["cryptsetup"],
        # The preparation PBO started on this very disk: it goes on, nothing is erased.
        "resume": {"encrypted": bool(pending.get("luks_uuid"))} if pending and state["volume_found"] else None,
    }


def prepare(
    db: Session, disk: ExternalDisk, *, encrypt: bool, recovery_key: str | None, erase: str | None, confirm_name: str | None
) -> ExternalDisk:
    """Destroys what the disk holds. The agent refuses unless `erase` names
    exactly its present content; the name of the disk is typed back here."""
    _require_usable(db, disk)
    if encrypt:
        _check_recovery_key(recovery_key)
    if erase and (confirm_name or "").strip() != (disk.display_name or "").strip():
        raise DirectFailure("decision_name_mismatch", "Type the disk name exactly to erase it.", status_code=status.HTTP_400_BAD_REQUEST)
    with _asked(db, disk, "prepare") as row:
        previous = row.pending
        pending = previous
        if pending is None or bool(pending.get("luks_uuid")) != encrypt:
            pending = {
                "partuuid": str(uuid.uuid4()),
                "fs_uuid": str(uuid.uuid4()),
                "luks_uuid": str(uuid.uuid4()) if encrypt else None,
                "key_encrypted": encrypt_value(secrets.token_hex(32)) if encrypt else None,
            }
            row.pending = pending
            db.commit()  # the key is safe before anything is written
        payload = {"serial": disk.serial_number, **_with_key(pending), "erase": erase, "recovery_key": recovery_key if encrypt else None}
        try:
            _agent("prepare", payload)
        except DirectFailure as exc:
            if exc.code != "host_agent_unreachable":
                row.pending = previous  # refused: nothing was written
            raise
    return disk


def mount(db: Session, disk: ExternalDisk) -> ExternalDisk:
    _require_usable(db, disk)
    _require_prepared(disk)
    with _asked(db, disk, "mount"):
        pass
    return disk


def replace_recovery_key(db: Session, disk: ExternalDisk, recovery_key: str) -> ExternalDisk:
    """The new key replaces every other one but PBO's."""
    _check_recovery_key(recovery_key)
    _require_usable(db, disk)
    if not _require_prepared(disk).encrypted:
        raise DirectFailure("not_encrypted", "This disk is not encrypted.")
    with _asked(db, disk, "recovery_key") as row:
        before = row.recovery_set_at
        row.recovery_set_at = None  # from here the former key may stop working at any moment
        db.commit()
        try:
            _agent("recovery-key", {"serial": disk.serial_number, **_with_key(_active(row) or {}), "recovery_key": recovery_key})
        except DirectFailure as exc:
            if exc.code != "host_agent_unreachable":
                row.recovery_set_at = before  # refused: nothing was written
            raise
    return disk


# --- for a backup run ----------------------------------------------------------------------
def _wait_turn(disk_id: int, checkpoint: Callable[[], None]) -> None:
    while is_running(disk_id):
        checkpoint()
        time.sleep(POLL_SECONDS)


def make_ready(db: Session, disk: ExternalDisk, checkpoint: Callable[[], None]) -> None:
    """Unlocks and mounts the disk, enables its storage, in the thread of the
    run. What the host says decides, not the last known state."""
    _wait_turn(disk.id, checkpoint)
    db.refresh(disk)
    db.refresh(disk.direct)
    state = host_state(disk)
    if state["mounted"] and state["volume_found"] and disk.direct.storage_enabled:
        disk.direct.mounted = True
        db.commit()
        return
    if not state["present"]:
        raise DirectFailure("disk_absent", "The disk is not plugged in.")
    _run_here(db, disk, "mount")


def _run_here(db: Session, disk: ExternalDisk, kind: str, **values: Any) -> None:
    """An operation in the calling thread; raises its failure."""
    row = _begin(db, disk, kind)
    try:
        row.operation = {**(row.operation or {}), **values}
        db.commit()
    except BaseException:
        _end(disk.id)
        raise
    _work(disk.id)
    db.refresh(disk)
    db.refresh(disk.direct)
    operation = disk.direct.operation or {}
    if operation.get("status") == "failed":
        raise DirectFailure(operation["code"], operation["message"], **_params(operation.get("params")))


def is_leaving(disk: ExternalDisk, run: ExternalBackupRun) -> bool:
    """The run was ejecting the disk when PBO stopped: it only has to finish."""
    operation = (disk.direct.operation if disk.direct else None) or {}
    return operation.get("kind") == "eject" and operation.get("status") == "running" and operation.get("run_id") == run.id


def eject_within_run(db: Session, disk: ExternalDisk, run: ExternalBackupRun) -> bool:
    """Last step of a backup. Never raises: the backup itself succeeded."""
    from app.services.disk_eject import AUTO_EJECTED_MESSAGE
    from app.services.external_backups import append_external_backup_run_log

    try:
        _wait_turn(disk.id, lambda: None)
        _run_here(db, disk, "eject", run_id=run.id)
    except Exception as exc:  # noqa: BLE001 - told in the journal, the backup stays a success
        db.rollback()
        reason = exc.message if isinstance(exc, DirectFailure) else f"unexpected error ({type(exc).__name__})"
        append_external_backup_run_log(db, run.id, step="eject_not_finished", message=f"Automatic eject failed: {reason}", stream="stderr")
        return False
    append_external_backup_run_log(db, run.id, step="ejected", message=AUTO_EJECTED_MESSAGE)
    return True


# --- the work, in the thread --------------------------------------------------------------
def _do_prepare(db: Session, disk: ExternalDisk, resumed: bool) -> None:
    row = disk.direct
    if row.pending is not None:
        pending = dict(row.pending)
        result, state = _follow(db, disk, "prepare", pending)
        if not state.get("volume_found"):  # an older preparation, not this one
            raise DirectFailure("interrupted", "The preparation was interrupted: start it again, it resumes where it stopped.")
        for name in ("partuuid", "fs_uuid", "luks_uuid", "key_encrypted"):
            setattr(row, name, pending.get(name))
        row.prepared_at = datetime.utcnow()
        row.recovery_set_at = row.prepared_at if result.get("recovery_set") else None
        row.pending = None
        row.volume_missing = False
        # Preparing a disk is approving it.
        disk.trusted = True
        disk.dedicated_backup_disk = True
        if disk.operator_decision != disk_events.APPROVED_SMALL:
            disk.operator_decision = None
        disk.usage_history = None
        disk.usage_alert_level = None
        db.add(_activity(disk, "prepared", "success", f"{disk.display_name} ({disk.serial_number}) prepared for backups on the Proxmox host."))
        _publish(db, disk)
    _do_mount(db, disk, resumed)


def _do_mount(db: Session, disk: ExternalDisk, resumed: bool) -> None:
    row = disk.direct
    fields = _active(row)
    if fields is None:
        raise DirectFailure("disk_not_prepared", "The disk is not prepared.")
    _start("mount", {"serial": disk.serial_number, **_with_key(fields)})
    _, state = _follow(db, disk, "mount", fields)
    row.mounted = True
    row.volume_missing = False
    _apply_usage(disk, state)
    _step(db, disk, "storage")
    _enable_storage(db, row, state)
    from app.services.direct_contents import after_mount

    after_mount(db, disk)


def _enable_storage(db: Session, row: DirectDisk, state: dict[str, Any]) -> None:
    try:
        direct_storage.enable(db, row, storage_id=str(state["storage_id"]), path=str(state["mount_path"]))
    except StorageError as exc:
        row.storage_error = exc.code
        db.commit()
        raise DirectFailure(exc.code, str(exc), storage=str(state["storage_id"])) from None


def _disable_storage(db: Session, row: DirectDisk) -> None:
    direct_storage.disable(db, row, path=f"{MOUNT_ROOT}/{(row.storage_id or '').removeprefix('pbo-')}")


def _do_recovery_key(db: Session, disk: ExternalDisk, resumed: bool) -> None:
    if resumed:  # nobody can tell which recovery key is on the disk now
        raise DirectFailure("recovery_key_interrupted", "The operation was interrupted: create a new recovery key.")
    row = disk.direct
    _follow(db, disk, "recovery_key", _active(row))
    row.recovery_set_at = datetime.utcnow()
    db.add(_activity(disk, "recovery_key", "success", f"New recovery key for {disk.display_name} ({disk.serial_number}); the former one no longer opens it."))


def _do_clean(db: Session, disk: ExternalDisk, resumed: bool) -> None:
    """After a removal without eject: what is left on the host, then the storage."""
    if _state(disk, None).get("dead"):
        _start("unmount", {"serial": disk.serial_number})
        _follow(db, disk, "unmount", None)
    if disk.direct.storage_enabled and not disk.direct.mounted:
        try:
            _disable_storage(db, disk.direct)
        except StorageError as exc:
            raise DirectFailure(exc.code, str(exc)) from None


# --- eject ----------------------------------------------------------------------------------
# Journal lines, coded in run_log.PBO_MESSAGES.
STORAGE_DISABLED = "Proxmox storage `{storage}` disabled."
STORAGE_NOT_DISABLED = "Proxmox storage `{storage}` could not be disabled: {reason}"
UNMOUNTING = "Writing the last data, then unmounting the disk on the Proxmox host."
UNMOUNTED = "Disk unmounted on the Proxmox host."
IN_USE = "The disk is in use by {users}: nothing was unmounted."
EJECT_FAILED = "The disk could not be ejected: {reason}"


def eject(db: Session, disk_id: int) -> ExternalDisk:
    """Manual eject, its own run in the history. Answers once it is over."""
    from app.services.disk_eject import _create_eject_activity
    from app.services.disk_guards import active_run_for

    disk = db.get(ExternalDisk, disk_id)
    if disk is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Disk not found")
    if disk_events.is_ejected(disk):
        raise DirectFailure("disk_already_ejected", "The disk is already ejected.")
    if active_run_for(db, disk.id) is not None:
        raise DirectFailure("run_active", "A run is using this disk.")
    if not disk.connected:
        raise DirectFailure("disk_not_connected", "The disk is not plugged in.")
    _refuse_vzdump(disk)
    name = str(_state(disk, None)["id"])
    update_gate.assert_open(db)
    row = _begin(db, disk, "eject")
    try:
        run = _create_eject_activity(db, disk, name, f"{MOUNT_ROOT}/{name}")
        row.operation = {**(row.operation or {}), "run_id": run.id}
        db.commit()
    except BaseException:
        _end(disk.id)
        raise
    _work(disk.id)
    db.expire_all()
    operation = disk.direct.operation or {}
    if operation.get("status") == "failed":
        raise DirectFailure(operation["code"], operation["message"], **_params(operation.get("params")))
    return disk


def _refuse_vzdump(disk: ExternalDisk) -> None:
    """A Proxmox backup of several machines has no file open between two of them:
    the agent alone would not see that it still needs the disk."""
    from app.services import direct_backup

    storage_id = disk.direct.storage_id if disk.direct else None
    try:
        busy = direct_backup.tasks_using(storage_id) if storage_id else []
    except Exception as exc:  # noqa: BLE001 - Proxmox silent: the agent still refuses a disk in use
        logger.info("Direct disk %s: Proxmox tasks not read (%s)", disk.id, type(exc).__name__)
        return
    if busy:
        raise DirectFailure("disk_in_use", "The disk is in use by a Proxmox backup.", users=[{"pid": None, "name": "vzdump"}])


def _do_eject(db: Session, disk: ExternalDisk, resumed: bool) -> None:
    from app.services.disk_eject import EJECT_NOT_FINISHED_STEP, EJECT_SUCCESS_MESSAGE  # what the UI knows as a failed eject
    from app.services.run_log import run_kind

    run = db.get(ExternalBackupRun, (disk.direct.operation or {}).get("run_id") or 0)
    if run is None:
        raise DirectFailure("interrupted", "The eject was interrupted: start it again.")
    within_backup = run_kind(run, disk) in {"backup", "restore"}  # the run goes on after its eject
    try:
        _eject_steps(db, disk, run)
        if not within_backup:
            _finish_run(db, run, BackupRunStatus.SUCCESS, EJECT_SUCCESS_MESSAGE, "ejected")
    except DirectFailure as exc:
        if within_backup:
            _back_in_service(db, disk)
            raise
        if exc.code == "disk_in_use":
            users = ", ".join(str(user.get("name")) + (f" ({user['pid']})" if user.get("pid") else "") for user in exc.params.get("users") or [])
            _log(db, run, IN_USE.format(users=users or "another program"), error=True)
        else:
            _log(db, run, EJECT_FAILED.format(reason=exc.message), error=True)
        _finish_run(db, run, BackupRunStatus.FAILED, exc.message, EJECT_NOT_FINISHED_STEP)
        _back_in_service(db, disk)
        raise
    except Exception:
        db.rollback()
        if not within_backup:
            _finish_run(db, run, BackupRunStatus.FAILED, "Unexpected error.", EJECT_NOT_FINISHED_STEP)
        raise


def _eject_steps(db: Session, disk: ExternalDisk, run: ExternalBackupRun) -> None:
    from app.services.disk_eject import mark_disk_ejected

    row = disk.direct
    _refuse_vzdump(disk)
    if row.storage_enabled:
        try:
            _disable_storage(db, row)
            _log(db, run, STORAGE_DISABLED.format(storage=row.storage_id))
        except StorageError as exc:
            # Not a reason to keep the disk: Proxmox writes nothing there once it
            # is unmounted (`is_mountpoint`). The watch tries again.
            _log(db, run, STORAGE_NOT_DISABLED.format(storage=row.storage_id, reason=exc))
    _log(db, run, UNMOUNTING)
    _start("unmount", {"serial": disk.serial_number, "spin_down": True})
    _follow(db, disk, "unmount", None)
    _log(db, run, UNMOUNTED)
    row.mounted = False
    mark_disk_ejected(disk)
    _publish(db, disk)


def _back_in_service(db: Session, disk: ExternalDisk) -> None:
    """A failed eject leaves the disk as it was: still mounted = still usable."""
    row = disk.direct
    try:
        state = _state(disk, _active(row))
        row.mounted = bool(state["mounted"])
        db.commit()
        if row.mounted and row.storage_id and not row.storage_enabled:
            _enable_storage(db, row, state)
    except DirectFailure as exc:
        logger.warning("Direct disk %s: state after a failed eject unknown (%s)", disk.id, exc.code)


def _log(db: Session, run: ExternalBackupRun, message: str, *, error: bool = False) -> None:
    from app.services.external_backups import append_external_backup_run_log

    append_external_backup_run_log(db, run.id, step="eject", message=message, **({"stream": "stderr"} if error else {}))


def _finish_run(db: Session, run: ExternalBackupRun, result: BackupRunStatus, message: str, step: str) -> None:
    db.refresh(run)
    run.status = result
    run.finished_at = run.last_log_at = datetime.utcnow()
    run.message = run.progress_message = message
    run.current_step = step
    db.commit()


WORK: dict[Any, Callable[[Session, ExternalDisk, bool], None]] = {
    "prepare": _do_prepare,
    "mount": _do_mount,
    "recovery_key": _do_recovery_key,
    "clean": _do_clean,
    "eject": _do_eject,
}


# --- pulled out, watch -----------------------------------------------------------------------
def _activity(disk: ExternalDisk, action: str, level: str, summary: str) -> ActivityEvent:
    return ActivityEvent(
        created_at=datetime.utcnow(),
        category="disk",
        action=action,
        status=level,
        summary=summary,
        details={"disk_id": disk.id, "serial": disk.serial_number},
    )


def pulled(db: Session, disk: ExternalDisk) -> None:
    """The disk left while mounted. What stays on the host is cleaned up in a
    thread: the caller may be the agent, waiting for the answer to its report."""
    row = disk.direct
    if row is None or not row.mounted or row.is_ejecting():
        return
    was_connected = disk.connected
    row.mounted = False
    disk.connected = False
    disk.presence_state = "absent"
    disk.handoff_status = "pulled"
    disk.verify_recommended = True
    disk.unsafe_removal_at = datetime.utcnow()
    db.add(_activity(disk, "unsafe_removal", "warning", f"{disk.display_name} ({disk.serial_number}) unplugged without eject while it was mounted."))
    db.commit()
    db.refresh(disk)
    disk_events.publish_report_events([], [disk] if was_connected else [], [] if was_connected else [disk])
    from app.services.direct_backup import interrupt

    interrupt(db, disk)  # first: a VM may wait for this disk
    notifications.unsafe_removal(disk)
    _clean(db, disk)


def _clean(db: Session, disk: ExternalDisk) -> None:
    if update_gate.current(db) is not None:
        return  # done after the update
    try:
        _begin(db, disk, "clean")
    except DirectFailure:
        return  # the operation in progress ends first; the watch comes back
    _spawn(_work, disk.id, False)


def refresh_usage(disk: ExternalDisk) -> None:
    """Room left on the disk, asked to the host now."""
    _apply_usage(disk, host_state(disk))


def _apply_usage(disk: ExternalDisk, state: dict[str, Any]) -> None:
    from app.services.disk_profile import record_usage

    usage = state.get("usage")
    if not usage:
        return
    gib = 1024**3
    disk.filesystem_total_gb = round(usage["total_bytes"] / gib)
    disk.filesystem_used_gb = round(usage["used_bytes"] / gib)
    disk.filesystem_free_gb = round(usage["free_bytes"] / gib)
    record_usage(disk)


def reconcile(db: Session) -> None:
    """The state of each prepared disk, as the host sees it. Also takes over the
    operations that a restart of the app interrupted."""
    for row in list(db.scalars(select(DirectDisk))):
        disk = row.disk
        with _lock:
            if disk.id in _running:
                continue
            _running.add(disk.id)  # nothing can start or end while this is read
        db.refresh(row)
        if (row.operation or {}).get("status") == "running" and not _belongs_to_backup(db, disk, row):
            _spawn(_work, disk.id, True)
            continue
        _end(disk.id)
        try:
            _reconcile_disk(db, disk, row)
        except DirectFailure as exc:
            db.rollback()
            logger.info("Direct disk %s not checked (%s)", disk.id, exc.code)


def _belongs_to_backup(db: Session, disk: ExternalDisk, row: DirectDisk) -> bool:
    """The eject of a backup that PBO did not finish: the run does it again."""
    run = db.get(ExternalBackupRun, (row.operation or {}).get("run_id") or 0)
    return run is not None and is_leaving(disk, run) and run.status == BackupRunStatus.RUNNING and run.auto_eject_after_success


def _reconcile_disk(db: Session, disk: ExternalDisk, row: DirectDisk) -> None:
    fields = _active(row)
    if fields is None:
        return
    state = _state(disk, fields)
    if is_running(disk.id):  # started meanwhile: this state is already old
        return
    if row.mounted and not state["mounted"] and (state["dead"] or not state["present"]):
        pulled(db, disk)
        return
    if state["dead"]:
        _clean(db, disk)
        return
    before = row.public()
    row.mounted = bool(state["mounted"])  # False after a restart of the host
    if state["present"]:
        row.volume_missing = not state["volume_found"]
    if row.mounted:
        _apply_usage(disk, state)
    db.commit()
    try:
        if row.mounted and not row.storage_enabled:
            _enable_storage(db, row, state)
        elif not row.mounted and row.storage_enabled:
            _disable_storage(db, row)
    except (DirectFailure, StorageError) as exc:
        logger.warning("Direct disk %s: Proxmox storage not updated (%s)", disk.id, exc)
    if row.public() != before:
        _publish(db, disk)
    if row.mounted and row.storage_enabled:
        from app.services.direct_backup import clean_leftovers

        clean_leftovers(db, disk)


async def watch(session_factory: Callable[[], Session], interval_seconds: float = WATCH_INTERVAL_SECONDS) -> None:
    """At the start of the app, then every 30 s. The first time, the backups that
    a stop of PBO left unfinished go on."""
    from app.services.direct_backup import resume_runs
    from app.services.engine_watch import in_thread
    from app.services.guest_restores import settle_leftovers

    def once() -> None:
        with session_factory() as db:
            reconcile(db)
            settle_leftovers(db)

    to_resume = True
    while True:
        try:
            await in_thread(once)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Direct disk watch failed (%s)", type(exc).__name__)
        try:
            if to_resume:
                await in_thread(resume_runs, session_factory)
                to_resume = False
        except Exception as exc:  # noqa: BLE001
            logger.warning("Unfinished backups not resumed (%s)", type(exc).__name__)
        await asyncio.sleep(interval_seconds)
