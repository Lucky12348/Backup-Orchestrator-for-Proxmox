"""Updates of PBO from its web UI (Phase 10).

PBO runs as `pbo` and cannot install anything. It only creates one empty file,
`update-request`, in its own data directory; a systemd unit of root sees it and
runs `update` (scripts/install/pbo-update.sh), which chooses the version by
itself. PBO then reads what root writes in /var/lib/pbo-update: `status.json`
and the journal. See docs/SECURITY.md.

An update is a row of `app_updates`: waiting → requested → running → success |
failed | rolled_back | cancelled. As long as it is open, nothing new starts
(services/update_gate.py). `tick()` moves it along and always ends it, also when
root never answers or PBO restarts in between.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from datetime import time as dtime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import versions
from app.core.config import get_settings
from app.models import ActivityEvent, AppSetting, AppUpdate, InboxItem, ScheduledBackupEvent, ScheduledBackupRun
from app.services import about, events, update_gate

logger = logging.getLogger(__name__)

UPDATE_DIR = Path(os.getenv("PBO_UPDATE_DIR", "/var/lib/pbo-update"))
PATH_UNIT = Path("/etc/systemd/system/pbo-update.path")
PROC = Path("/proc")
REQUEST_NAME = "update-request"
COMMAND = "update"
DIAGNOSTIC_COMMAND = "journalctl -u pbo-update.service -u pbo.service -n 100 --no-pager"

# Root starts within a second; after this it never will (unit removed, masked…).
START_TIMEOUT = timedelta(seconds=120)
# `update` disappeared without writing its result: the time for the recovery
# unit to take over after a restart of the machine.
GONE_SECONDS = 90.0
LOG_LIMIT = 64 * 1024

ANNOUNCED_KEY = "meta.update_announced"
IGNORED_KEY = "meta.update_ignored"
AUTO_SLOT_KEY = "meta.update_auto_slot"
AUTO_RESULT_KEY = "meta.update_auto_result"
AUTO_WINDOW = timedelta(hours=1)
# No automatic update when a planned backup is this close.
QUIET_BEFORE = timedelta(hours=2)
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")

TICK_SECONDS = 3.0
CHORES_SECONDS = 60.0

_gone_since: float | None = None


def _refuse(code: str, message: str, **params: Any) -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"code": code, "message": message, **params})


# --- What root says -------------------------------------------------------------------------


def read_status() -> dict[str, Any] | None:
    try:
        data = json.loads((UPDATE_DIR / "status.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _is_alive(report: dict[str, Any]) -> bool:
    """Its process still runs: same number AND same start."""
    try:
        line = (PROC / str(int(report["pid"])) / "stat").read_text(encoding="utf-8", errors="replace")
        return line.rpartition(")")[2].split()[19] == str(report["pid_start"])
    except (OSError, KeyError, ValueError, TypeError, IndexError):
        return False


def _utc(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(UTC).replace(tzinfo=None)
    except ValueError:
        return None


def read_log() -> str:
    try:
        with (UPDATE_DIR / "update.log").open("rb") as file:
            file.seek(0, os.SEEK_END)
            file.seek(max(0, file.tell() - LOG_LIMIT))
            text = file.read().decode("utf-8", errors="replace")
    except OSError:
        return ""
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def can_request() -> bool:
    """The units of root are there: an installation gets them with its first
    `update` by hand; before, the UI shows the command."""
    return PATH_UNIT.exists()


def _request_file() -> Path:
    from app.services.disk_photos import data_dir

    return data_dir() / REQUEST_NAME


def _drop_request() -> None:
    path = _request_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()


def _withdraw_request() -> None:
    _request_file().unlink(missing_ok=True)


# --- One update ----------------------------------------------------------------------------------


def request(db: Session, *, trigger: str, username: str | None = None, when_idle: bool = False) -> AppUpdate:
    """Closes the gate, then asks root as soon as nothing runs."""
    from app.services.external_backups import _external_backup_run_lock

    if not can_request():
        raise _refuse("update_not_ready", "Run `update` once in the container: it installs what the web UI needs.")
    latest = about.latest_release()
    if latest is None:
        raise _refuse("update_unknown", "The available version could not be read.")
    installed = about.installed_version()
    if not about.update_available(installed, latest["version"]):
        raise _refuse("update_nothing", "PBO is already up to date.")
    with _external_backup_run_lock:
        update_gate.hold(db)
        if update_gate.current(db) is not None:
            raise _refuse(update_gate.CODE, "An update is already under way.")
        running = _operations(db)
        if running and not when_idle:
            raise _refuse("update_busy", "An operation is running.", operations=running)
        row = AppUpdate(
            trigger=trigger, status="waiting", from_version=installed, to_version=latest["version"], requested_by=username, notes=latest["notes"]
        )
        db.add(row)
        db.commit()
    tick(db)
    return row


def _operations(db: Session) -> list[dict[str, Any]]:
    from app.services import run_control

    running = update_gate.operations(db)
    # The disk pulled out ends a run at once; its thread may still be tidying up.
    known = {item["run_id"] for item in running}
    running.extend({"kind": "backup", "run_id": run_id, "disk_id": None, "disk": None} for run_id in run_control.executing() if run_id not in known)
    return running


def cancel(db: Session) -> AppUpdate:
    """Only while it waits: once root has started, nothing here can stop it."""
    update_gate.hold(db)
    row = update_gate.current(db)
    if row is None:
        raise _refuse("update_none", "There is no update to cancel.")
    if row.status != "waiting":
        raise _refuse("update_started", "The update has started: it can no longer be cancelled.")
    _finish(db, row, "cancelled")
    return row


def tick(db: Session, now: datetime | None = None) -> None:
    """Moves the open update along. Called every few seconds."""
    global _gone_since
    row = update_gate.current(db)
    if row is None:
        _gone_since = None
        return
    now = now or datetime.utcnow()
    report = read_status()
    if row.status != "running":
        started = _utc((report or {}).get("started_at"))
        asked = row.requested_at
        if report is not None and started is not None and asked is not None and started >= asked.replace(microsecond=0):
            row.status = "running"
            _save(db)
        elif row.status == "waiting":
            update_gate.hold(db)
            db.refresh(row)  # cancelled meanwhile?
            if row.status == "waiting" and not _operations(db):
                # Written before the signal: root may answer before the next line.
                row.requested_at = now
                row.status = "requested"
                _save(db)
                _drop_request()
            return
        elif now - (asked or now) > START_TIMEOUT:
            _withdraw_request()
            _finish(db, row, "failed", "update_not_started", "Root never started the update.")
            return
        else:
            return

    state = (report or {}).get("state")
    if state == "running" and _is_alive(report or {}):
        _gone_since = None
        if report["to"] and report["to"] != row.to_version:
            row.to_version = report["to"]  # root chose by itself: a newer one was published
            row.notes = None
            _save(db)
        return
    if state in (None, "running"):
        _gone_since = _gone_since if _gone_since is not None else time.monotonic()
        if time.monotonic() - _gone_since > GONE_SECONDS:
            if about.installed_version() == row.to_version != row.from_version:
                _finish(db, row, "success")  # only its last lines are missing: the new version runs
            else:
                _finish(db, row, "failed", "update_interrupted", "The update stopped without a result.")
        return
    code, message = str(report.get("code") or "") or None, str(report.get("message") or "") or None
    row.to_version = report.get("to") or row.to_version
    if state == "success" or (state == "up_to_date" and about.installed_version() == row.to_version != row.from_version):
        _finish(db, row, "success")
    elif state == "up_to_date":
        _finish(db, row, "failed", "update_nothing", "PBO is already up to date.")
    elif state in ("rolled_back", "rollback_failed"):
        _finish(db, row, "rolled_back", code, message)
    else:
        _finish(db, row, "failed", code, message)


def _save(db: Session) -> None:
    db.commit()
    events.publish("app.update", {})


def _finish(db: Session, row: AppUpdate, state: str, code: str | None = None, message: str | None = None) -> None:
    """The gate opens again, whatever happened."""
    global _gone_since
    from app.services import notifications

    _gone_since = None
    row.status, row.code, row.message = state, code, message
    row.finished_at = datetime.utcnow()
    db.add(
        ActivityEvent(
            category="app",
            action=f"app_update_{state}",
            status={"success": "success", "cancelled": "info"}.get(state, "error"),
            summary=f"PBO: update {row.from_version} -> {row.to_version or '?'}: {state}. {message or ''}".strip(),
            details={"update_id": row.id, "from": row.from_version, "to": row.to_version, "code": code, "trigger": row.trigger},
        )
    )
    _save(db)
    if state == "success":
        notifications.app_updated(row.to_version or about.installed_version())
    elif state != "cancelled":
        notifications.app_update_failed(row.id, row.to_version, row.from_version, state)


def mark_seen(db: Session) -> None:
    for row in db.scalars(select(AppUpdate).where(AppUpdate.finished_at.is_not(None), AppUpdate.seen_at.is_(None))):
        row.seen_at = datetime.utcnow()
    db.commit()


# --- What the UI shows ------------------------------------------------------------------------------


def _iso(value: datetime | None) -> str | None:
    return value.isoformat(timespec="seconds") + "Z" if value else None


def view(row: AppUpdate) -> dict[str, Any]:
    return {
        "id": row.id,
        "trigger": row.trigger,
        "status": row.status,
        "from_version": row.from_version,
        "to_version": row.to_version,
        "requested_by": row.requested_by,
        "code": row.code,
        "message": row.message,
        "notes": row.notes,
        "created_at": _iso(row.created_at),
        "finished_at": _iso(row.finished_at),
        "seen": row.seen_at is not None,
    }


def overview(db: Session, *, refresh: bool = False) -> dict[str, Any]:
    installed = about.installed_version()
    latest = about.latest_release(refresh=refresh)
    row = update_gate.current(db)
    last = db.scalar(select(AppUpdate).where(AppUpdate.finished_at.is_not(None)).order_by(AppUpdate.id.desc()).limit(1))
    report = read_status() if row is not None and row.status == "running" else None
    settings = get_settings()
    return {
        "installed": installed,
        "available": latest,
        "update_available": about.update_available(installed, latest["version"] if latest else None),
        "major": bool(latest and versions.is_major(installed, latest["version"])),
        "ignored": bool(latest and _marker(db, IGNORED_KEY) == latest["version"]),
        "can_request": can_request(),
        "command": COMMAND,
        "diagnostic_command": DIAGNOSTIC_COMMAND,
        "operations": _operations(db),
        "current": view(row) if row else None,
        "step": (report or {}).get("step"),
        "last": view(last) if last else None,
        "auto": {"enabled": settings.auto_update_app, "last": json.loads(_marker(db, AUTO_RESULT_KEY) or "null")},
    }


def ignore(db: Session, version: str) -> None:
    """No more line about this version; the next one is announced."""
    _set_marker(db, IGNORED_KEY, version)
    for item in db.scalars(select(InboxItem).where(InboxItem.event == "app_update_available")):
        if (item.params or {}).get("version") == version:
            db.delete(item)
    db.commit()
    events.publish("inbox.updated", {})


def _marker(db: Session, key: str) -> str | None:
    row = db.get(AppSetting, key)
    return row.value if row else None


def _set_marker(db: Session, key: str, value: str) -> None:
    row = db.get(AppSetting, key) or AppSetting(key=key)
    row.value = value
    db.add(row)


# --- Announcing and installing alone ---------------------------------------------------------------


def announce(db: Session) -> None:
    """One line in the inbox for each new version."""
    from app.services import notifications

    latest = about.latest_release()
    if latest is None or not about.update_available(about.installed_version(), latest["version"]):
        return
    version = latest["version"]
    if version in (_marker(db, ANNOUNCED_KEY), _marker(db, IGNORED_KEY)):
        return
    _set_marker(db, ANNOUNCED_KEY, version)
    db.commit()
    notifications.app_update_available(version)


def _slot(now: datetime) -> datetime | None:
    """The chosen day and time, when `now` is in the hour that follows it."""
    settings = get_settings()
    try:
        zone = ZoneInfo(settings.timezone or "UTC")
        at = dtime.fromisoformat(settings.auto_update_time)
    except (KeyError, ValueError):
        return None
    local = now.replace(tzinfo=UTC).astimezone(zone)
    for days in (0, 1):  # a slot at 23:30 also covers the start of the next day
        slot = datetime.combine(local.date() - timedelta(days=days), at, zone)
        if timedelta(0) <= local - slot < AUTO_WINDOW and settings.auto_update_day in ("any", WEEKDAYS[slot.weekday()]):
            return slot
    return None


def _planned_soon(db: Session, now: datetime) -> bool:
    from app.services.planning_scheduler import NOT_STARTED_STATUSES, _open_occurrences

    waiting = select(ScheduledBackupRun.id).where(
        ScheduledBackupRun.status.in_(NOT_STARTED_STATUSES),
        ScheduledBackupRun.window_starts_at <= now + QUIET_BEFORE,
        ScheduledBackupRun.window_ends_at >= now,
    )
    if db.scalar(waiting.limit(1)) is not None:
        return True
    planned = select(ScheduledBackupEvent).where(ScheduledBackupEvent.enabled.is_(True), ScheduledBackupEvent.deleted_at.is_(None))
    return any(next(iter(_open_occurrences(db, event, now)), datetime.max) <= now + QUIET_BEFORE for event in db.scalars(planned))


def auto(db: Session, now: datetime | None = None) -> str | None:
    """At the chosen time, once per slot. Returns why nothing was started, None
    when it is not the time (or an update started)."""
    settings = get_settings()
    now = now or datetime.utcnow()
    slot = _slot(now) if settings.auto_update_app else None
    if slot is None or _marker(db, AUTO_SLOT_KEY) == slot.isoformat():
        return None
    _set_marker(db, AUTO_SLOT_KEY, slot.isoformat())
    db.commit()
    latest = about.latest_release(refresh=True)
    version = latest["version"] if latest else None
    reason = _auto_refusal(db, version, now)
    if reason is None:
        try:
            request(db, trigger="auto")
        except HTTPException as exc:
            db.rollback()
            reason = exc.detail["code"]
    _set_marker(db, AUTO_RESULT_KEY, json.dumps({"at": _iso(now), "version": version, "result": reason or "started"}))
    db.commit()
    logger.info("Automatic update: %s", reason or f"{version} requested")
    return reason


def _auto_refusal(db: Session, version: str | None, now: datetime) -> str | None:
    installed = about.installed_version()
    if version is None:
        return "update_unknown"
    if not about.update_available(installed, version):
        return "update_nothing"
    if versions.is_major(installed, version):
        return "auto_major"
    failed = select(AppUpdate.id).where(AppUpdate.to_version == version, AppUpdate.status.in_(("failed", "rolled_back")))
    if db.scalar(failed.limit(1)) is not None:
        return "auto_failed_before"
    if _planned_soon(db, now):
        return "auto_planned_soon"
    return None


async def watch(session_factory: Callable[[], Session]) -> None:
    loop = asyncio.get_running_loop()
    next_chores = 0.0

    def turn(chores: bool) -> None:
        with session_factory() as db:
            tick(db)
            if chores:
                announce(db)
                auto(db)

    while True:
        chores = time.monotonic() >= next_chores
        if chores:
            next_chores = time.monotonic() + CHORES_SECONDS
        try:
            await loop.run_in_executor(None, turn, chores)
        except Exception:
            logger.exception("The updates of PBO could not be checked")
        await asyncio.sleep(TICK_SECONDS)
