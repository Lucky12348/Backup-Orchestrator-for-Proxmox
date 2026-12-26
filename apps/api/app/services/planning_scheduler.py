from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.db.session import SessionLocal
from app.models import (
    BackupRunStatus,
    ExternalBackupRun,
    ExternalDisk,
    ScheduledBackupEvent,
    ScheduledBackupRun,
    ScheduledBackupRunStatus,
    ScheduledBackupStartMode,
)
from app.models.scheduled_backup import BACKUPS_NOT_AVAILABLE, WITHDRAWN_RUN
from app.models.app_setting import AppSetting
from app.services import recurrence
from app.services import notifications, update_gate
from app.services.disk_identity import (
    disk_matches_serial,
    serial_aliases,
    serials_match,
)
from app.services.engines import get_engine
from app.services.external_backups import (
    execute_external_backup_run,
    run_external_backup,
)
from app.services.run_control import CANCELLED_STEP

logger = logging.getLogger(__name__)
_scheduler_stop = threading.Event()
_scheduler_thread: threading.Thread | None = None
# One planning change at a time (single process): without it, a tick holding a
# run it read as "pending" could start the backup of a planning being deleted.
# Take it BEFORE reading the planning, commit before releasing it.
planning_lock = threading.RLock()

# Planned runs whose backup has not started: they disappear with their planning.
NOT_STARTED_STATUSES = (
    ScheduledBackupRunStatus.PENDING,
    ScheduledBackupRunStatus.WAITING_FOR_DISK,
    ScheduledBackupRunStatus.WAITING_FOR_CONFIRMATION,
    ScheduledBackupRunStatus.WAITING_FOR_EXTERNAL_BACKUP,
)
DIRECT_MARKER_KEY = "meta.direct_plannings_since"
# What decides when a planned run happens and with which disk.
SCHEDULE_FIELDS = (
    "recurrence_type",
    "recurrence_config",
    "timezone",
    "window_starts_at",
    "window_duration_minutes",
    "disk_serial",
    "rotation_disk_serials",
)


class PlanningRunActiveError(Exception):
    """The planning cannot be deleted: its backup is running."""

    def __init__(self, backup_run_id: int) -> None:
        super().__init__("The backup of this planning is running.")
        self.backup_run_id = backup_run_id


class OccurrenceNotSkippableError(Exception):
    """`code`: planning_nothing_to_skip | planning_occurrence_changed."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def start_planning_scheduler(settings: Settings | None = None) -> None:
    current_settings = settings or get_settings()
    if not current_settings.planning_scheduler_enabled:
        return
    global _scheduler_thread
    if _scheduler_thread is not None and _scheduler_thread.is_alive():
        return
    _scheduler_stop.clear()
    _scheduler_thread = threading.Thread(
        target=_scheduler_loop,
        args=(current_settings.planning_scheduler_interval_seconds,),
        daemon=True,
        name="pbo-planning-scheduler",
    )
    _scheduler_thread.start()


def stop_planning_scheduler() -> None:
    _scheduler_stop.set()
    if _scheduler_thread is not None:
        _scheduler_thread.join(timeout=2)


def scheduler_tick(now: datetime | None = None) -> None:
    current_time = now or datetime.utcnow()
    with planning_lock, SessionLocal() as db:
        create_due_runs(db, current_time)
        process_runs(db, current_time)


def open_direct_plannings(db: Session, now: datetime | None = None) -> None:
    """Once, at the first start of a version that runs plannings in direct mode:
    what was due before is closed, so the plannings made with an earlier version
    start at their next date and not all at once."""
    if get_engine().uses_pbs or db.get(AppSetting, DIRECT_MARKER_KEY) is not None:
        return
    now = now or datetime.utcnow()
    with planning_lock:
        for event in db.scalars(select(ScheduledBackupEvent).where(ScheduledBackupEvent.enabled.is_(True), ScheduledBackupEvent.deleted_at.is_(None))):
            for occurrence in expand_occurrences(event, now - timedelta(hours=24), now):
                _ensure_run(db, event, occurrence, now)
        db.flush()
        due = select(ScheduledBackupRun).where(ScheduledBackupRun.status.in_(NOT_STARTED_STATUSES), ScheduledBackupRun.window_starts_at <= now)
        for run in db.scalars(due):
            _withdraw_run(db, db.get(ScheduledBackupEvent, run.event_id), run, now, reason=BACKUPS_NOT_AVAILABLE)
        db.add(AppSetting(key=DIRECT_MARKER_KEY, value=now.isoformat()))
        db.commit()


def create_due_runs(db: Session, now: datetime) -> None:
    events = list(
        db.scalars(
            select(ScheduledBackupEvent).where(
                ScheduledBackupEvent.enabled.is_(True),
                ScheduledBackupEvent.deleted_at.is_(None),
            )
        )
    )
    for event in events:
        _ensure_runs(db, event, now, now + timedelta(hours=24))
    db.commit()


def _ensure_runs(db: Session, event: ScheduledBackupEvent, now: datetime, until: datetime) -> None:
    window = timedelta(minutes=event.window_duration_minutes)
    for occurrence in expand_occurrences(event, now - timedelta(hours=24), until):
        # A window already over when the planning was (re)scheduled or enabled
        # was never this planning's: no "missed" run nor alert for it.
        if occurrence + window >= event.updated_at:
            _ensure_run(db, event, occurrence, now)


def delete_planning(db: Session, event: ScheduledBackupEvent) -> None:
    """Soft delete. The runs that have not started are cancelled in the same
    transaction; only a running backup refuses (PlanningRunActiveError)."""
    now = datetime.utcnow()
    for run in db.scalars(
        select(ScheduledBackupRun).where(
            ScheduledBackupRun.event_id == event.id, ScheduledBackupRun.status == ScheduledBackupRunStatus.RUNNING
        )
    ):
        _sync_linked_backup_state(db, event, run, now)  # finished since the last tick?
        if run.status == ScheduledBackupRunStatus.RUNNING and run.backup_run_id is not None:
            raise PlanningRunActiveError(run.backup_run_id)
    withdraw_runs(db, event, now)
    event.enabled = False
    event.deleted_at = now
    event.updated_at = now
    db.add(event)
    db.commit()


def update_planning(db: Session, event: ScheduledBackupEvent, values: dict) -> None:
    """Apply an edit. Disabled, or its schedule or disks changed: the runs
    waiting for the old one are cancelled, the new ones created at once."""
    now = datetime.utcnow()
    before = (event.enabled, *(getattr(event, field) for field in SCHEDULE_FIELDS))
    for field, value in values.items():
        setattr(event, field, value)
    event.updated_at = now
    if before != (event.enabled, *(getattr(event, field) for field in SCHEDULE_FIELDS)):
        withdraw_runs(db, event, now)
        db.flush()  # the session does not autoflush: _ensure_run reads the runs back
        if event.enabled:
            _ensure_runs(db, event, now, now + timedelta(hours=24))
    db.add(event)
    db.commit()


def withdraw_runs(db: Session, event: ScheduledBackupEvent, now: datetime) -> None:
    for run in db.scalars(
        select(ScheduledBackupRun).where(
            ScheduledBackupRun.event_id == event.id, ScheduledBackupRun.status.in_(NOT_STARTED_STATUSES)
        )
    ):
        _withdraw_run(db, event, run, now)


def _withdraw_run(
    db: Session, event: ScheduledBackupEvent, run: ScheduledBackupRun, now: datetime, reason: str | None = WITHDRAWN_RUN
) -> None:
    run.status = ScheduledBackupRunStatus.CANCELLED
    run.finished_at = now
    run.updated_at = now
    run.error = reason
    db.add(run)
    if run.reminder_sent_at is not None:  # maybe still held (quiet hours, daily summary)
        notifications.withdraw_disk_to_plug(db, f"{event.id}:{run.scheduled_for.isoformat()}")


def _open_occurrences(db: Session, event: ScheduledBackupEvent, after: datetime) -> list[datetime]:
    """Occurrences from `after` on that may still start a backup: neither
    started, finished nor cancelled by the operator."""
    closed = {
        run.scheduled_for
        for run in db.scalars(
            select(ScheduledBackupRun).where(ScheduledBackupRun.event_id == event.id, ScheduledBackupRun.scheduled_for >= after)
        )
        if run.status not in NOT_STARTED_STATUSES
        and not (run.status == ScheduledBackupRunStatus.CANCELLED and run.error == WITHDRAWN_RUN)
    }
    return [item for item in expand_occurrences(event, after, after + timedelta(days=370)) if item not in closed]


def upcoming_disks(db: Session, event: ScheduledBackupEvent, now: datetime) -> list[tuple[datetime, str]]:
    """The next date of each disk of the rotation, the soonest first: the first
    one is the next backup (a skipped date does not count) and its disk."""
    runs = {
        run.scheduled_for: run
        for run in db.scalars(select(ScheduledBackupRun).where(ScheduledBackupRun.event_id == event.id, ScheduledBackupRun.scheduled_for >= now))
    }
    dates: dict[str, datetime] = {}
    waited = set(recurrence.rotation_serials(event))
    for occurrence in _open_occurrences(db, event, now):
        dates.setdefault(recurrence.expected_serial(event, occurrence, runs.get(occurrence)), occurrence)
        if waited <= dates.keys():
            break
    return [(at, serial) for serial, at in dates.items()]


def skippable_occurrence(db: Session, event: ScheduledBackupEvent, now: datetime) -> datetime | None:
    """What "Skip the next occurrence" cancels: the one waiting now (for its
    disk, a confirmation…), else the next one. None when disabled."""
    if not event.enabled or event.deleted_at is not None:
        return None
    return next(iter(_open_occurrences(db, event, now - timedelta(minutes=event.window_duration_minutes))), None)


def skip_occurrence(db: Session, event: ScheduledBackupEvent, scheduled_for: datetime, now: datetime | None = None) -> ScheduledBackupRun:
    """Cancel ONE occurrence, the others stay planned. `scheduled_for` = the one
    the operator saw: a double click or an old page never skips the next too."""
    now = now or datetime.utcnow()
    expected = skippable_occurrence(db, event, now)
    if expected is None:
        raise OccurrenceNotSkippableError("planning_nothing_to_skip", "This planning has no occurrence to skip.")
    if expected != scheduled_for:
        raise OccurrenceNotSkippableError("planning_occurrence_changed", "The next occurrence is no longer this one.")
    run = _ensure_run(db, event, expected, now)
    # No WITHDRAWN_RUN: like the operator's Cancel, the scheduler never plans it again.
    _withdraw_run(db, event, run, now, reason=None)
    db.commit()
    db.refresh(run)
    return run


def process_runs(db: Session, now: datetime) -> None:
    runs = list(
        db.scalars(
            select(ScheduledBackupRun).where(
                ScheduledBackupRun.status.in_(
                    [*NOT_STARTED_STATUSES, ScheduledBackupRunStatus.RUNNING]
                )
            )
        )
    )
    for run in runs:
        event = db.get(ScheduledBackupEvent, run.event_id)
        if event is None:
            continue
        if not event.enabled or event.deleted_at is not None:
            # A backup already running still ends; nothing else may start.
            _sync_linked_backup_state(db, event, run, now)
            if run.status in NOT_STARTED_STATUSES:
                _withdraw_run(db, event, run, now)
            continue
        _process_run(db, event, run, now)
    db.commit()


def handle_disk_detected(db: Session, disk: ExternalDisk, now: datetime | None = None) -> None:
    with planning_lock:
        _handle_disk_detected(db, disk, now or datetime.utcnow())


def _handle_disk_detected(db: Session, disk: ExternalDisk, current_time: datetime) -> None:
    events = list(
        db.scalars(
            select(ScheduledBackupEvent).where(
                ScheduledBackupEvent.enabled.is_(True),
                ScheduledBackupEvent.deleted_at.is_(None),
            )
        )
    )
    events = [event for event in events if _event_uses_disk(event, disk)]
    for event in events:
        _ensure_runs(db, event, current_time, current_time + timedelta(hours=1))
    db.commit()

    runs = list(
        db.scalars(
            select(ScheduledBackupRun).where(
                ScheduledBackupRun.status.in_(
                    [ScheduledBackupRunStatus.PENDING, ScheduledBackupRunStatus.WAITING_FOR_DISK]
                )
            )
        )
    )
    for run in runs:
        event = db.get(ScheduledBackupEvent, run.event_id)
        if event is None or not event.enabled or event.deleted_at is not None or not _disk_matches_event_serial(disk, run_disk_serial(event, run)):
            continue
        if not (run.window_starts_at <= current_time <= update_gate.extended_deadline(db, run.window_starts_at, run.window_ends_at, current_time)):
            continue
        if run.disk_seen_at is None:
            run.disk_seen_at = current_time
        _advance_detected_run(db, event, run, current_time)
    db.commit()


def confirm_planning_run(db: Session, run_id: int) -> ScheduledBackupRun:
    run = _get_run_or_raise(db, run_id)
    event = db.get(ScheduledBackupEvent, run.event_id)
    if event is None or not event.enabled or event.deleted_at is not None:
        raise ValueError("Scheduled event not found.")
    now = datetime.utcnow()
    if run.status != ScheduledBackupRunStatus.WAITING_FOR_CONFIRMATION:
        raise ValueError("Run is not waiting for confirmation.")
    if now > update_gate.extended_deadline(db, run.window_starts_at, run.window_ends_at, now):
        run.status = ScheduledBackupRunStatus.CANCELLED
        run.finished_at = now
        run.error = "Confirmation arrived after the planned window."
        db.add(run)
        db.commit()
        db.refresh(run)
        return run
    _start_run(db, event, run, now, notify_auto_start=False)
    db.commit()
    db.refresh(run)
    return run


def cancel_planning_run(db: Session, run_id: int) -> ScheduledBackupRun:
    run = _get_run_or_raise(db, run_id)
    if run.status in {ScheduledBackupRunStatus.SUCCESS, ScheduledBackupRunStatus.FAILURE, ScheduledBackupRunStatus.CANCELLED}:
        return run
    now = datetime.utcnow()
    run.status = ScheduledBackupRunStatus.CANCELLED
    run.finished_at = now
    run.updated_at = now
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


def run_event_now(db: Session, event_id: int) -> ScheduledBackupRun:
    event = db.get(ScheduledBackupEvent, event_id)
    if event is None or event.deleted_at is not None:
        raise ValueError("Scheduled event not found.")
    now = datetime.utcnow()
    run = ScheduledBackupRun(
        event_id=event.id,
        scheduled_for=now,
        window_starts_at=now,
        window_ends_at=now + timedelta(minutes=event.window_duration_minutes),
        status=ScheduledBackupRunStatus.PENDING,
        disk_serial=_run_now_serial(db, event, now),
        created_at=now,
        updated_at=now,
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    _start_run(db, event, run, now, notify_auto_start=False)
    db.commit()
    db.refresh(run)
    return run


def _run_now_serial(db: Session, event: ScheduledBackupEvent, now: datetime) -> str:
    for serial in recurrence.rotation_serials(event):
        if _get_present_disk(db, serial) is not None:
            return serial
    upcoming = upcoming_disks(db, event, now)
    return upcoming[0][1] if upcoming else event.disk_serial


def group_filter_for(vm_groups: list[str] | None) -> list[str] | None:
    """["vm/100", "ct/101"] → PBS sync `group-filter` values; None = everything."""
    groups = [str(item).strip() for item in (vm_groups or []) if str(item).strip()]
    return [f"group:{group}" for group in groups] or None


def expand_occurrences(event: ScheduledBackupEvent, range_start: datetime, range_end: datetime) -> list[datetime]:
    """Occurrences in naive UTC, repeating the local time of `event.timezone`
    (services/recurrence.py: DST-safe, every N days/weeks/months)."""
    if event.deleted_at is not None:
        return []
    occurrences = recurrence.expand(event, range_start, range_end)
    logger.debug(
        "planning occurrence expansion event_id=%s recurrence=%s count=%s range_start=%s range_end=%s",
        event.id,
        getattr(event.recurrence_type, "value", event.recurrence_type),
        len(occurrences),
        range_start.isoformat(timespec="seconds"),
        range_end.isoformat(timespec="seconds"),
    )
    return occurrences


def run_disk_serial(event: ScheduledBackupEvent, run: ScheduledBackupRun) -> str:
    """The disk this planned run expects (rotation); older runs: the event's."""
    return recurrence.expected_serial(event, run.scheduled_for, run)


def _event_uses_disk(event: ScheduledBackupEvent, disk: ExternalDisk) -> bool:
    return any(_disk_matches_event_serial(disk, serial) for serial in recurrence.rotation_serials(event))


def _process_run(db: Session, event: ScheduledBackupEvent, run: ScheduledBackupRun, now: datetime) -> None:
    _sync_linked_backup_state(db, event, run, now)
    if run.status in {ScheduledBackupRunStatus.SUCCESS, ScheduledBackupRunStatus.FAILURE, ScheduledBackupRunStatus.CANCELLED}:
        return

    if run.reminder_sent_at is None and now >= run.window_starts_at - timedelta(minutes=event.notify_before_minutes):
        serial = run_disk_serial(event, run)
        notifications.disk_to_plug(
            _disk_for_serial(db, serial),
            event.title,
            _local_time(event, run.window_starts_at),
            disk_label=_serial_label(db, serial),
            occurrence=f"{event.id}:{run.scheduled_for.isoformat()}",
        )
        run.reminder_sent_at = now

    late = now > update_gate.extended_deadline(db, run.window_starts_at, run.window_ends_at, now)
    if late and _can_mark_missed(run):
        run.status = ScheduledBackupRunStatus.MISSED
        run.finished_at = now
        run.error = "Planned window expired."
        event.last_status = run.status.value
        event.last_completed_at = now
        serial = run_disk_serial(event, run)
        notifications.rotation_missed(_disk_for_serial(db, serial), event.title, disk_label=_serial_label(db, serial), occurrence=str(run.id))
        db.add_all([event, run])
        return
    if late:
        run.updated_at = now
        db.add(run)
        return

    if now < run.window_starts_at:
        db.add(run)
        return

    disk = _get_present_disk(db, run_disk_serial(event, run))
    if disk is None:
        if run.status == ScheduledBackupRunStatus.PENDING:
            run.status = ScheduledBackupRunStatus.WAITING_FOR_DISK
        db.add(run)
        return

    if run.disk_seen_at is None:
        run.disk_seen_at = now
    _advance_detected_run(db, event, run, now)


def _advance_detected_run(db: Session, event: ScheduledBackupEvent, run: ScheduledBackupRun, now: datetime) -> None:
    if run.backup_run_id is not None:
        return
    if event.start_mode == ScheduledBackupStartMode.MANUAL_CONFIRMATION:
        if run.status != ScheduledBackupRunStatus.WAITING_FOR_CONFIRMATION:
            run.status = ScheduledBackupRunStatus.WAITING_FOR_CONFIRMATION
        run.updated_at = now
        db.add(run)
        return
    _start_run(db, event, run, now, notify_auto_start=True)


def _start_run(
    db: Session,
    event: ScheduledBackupEvent,
    run: ScheduledBackupRun,
    now: datetime,
    *,
    notify_auto_start: bool,
) -> None:
    if _external_backup_running(db):
        run.error = "Another external backup is already running."
        run.status = ScheduledBackupRunStatus.WAITING_FOR_EXTERNAL_BACKUP
        run.updated_at = now
        db.add(run)
        return
    serial = run_disk_serial(event, run)
    disk = _get_present_disk(db, serial) or _get_disk_by_serial_identity(db, serial)
    if disk is None:
        run.status = ScheduledBackupRunStatus.WAITING_FOR_DISK
        run.updated_at = now
        db.add(run)
        return

    def link(backup_run: ExternalBackupRun) -> None:
        # In the transaction that creates the backup: if PBO stops right after,
        # the planned run knows its backup and does not start another one.
        run.status = ScheduledBackupRunStatus.RUNNING
        run.backup_run_id = backup_run.id
        run.started_at = run.updated_at = now
        run.error = None
        event.last_status = run.status.value
        event.last_triggered_at = now
        db.add_all([event, run])

    try:
        backup_run = run_external_backup(
            db,
            disk.id,
            confirmation=True,
            datastore_name=event.datastore,
            # B24: the eject is the last step of the same run (one run, one modal).
            auto_eject_after_success=bool(event.auto_eject_after_success),
            group_filter=group_filter_for(event.vm_groups),
            verify_after_backup=bool(event.verify_after_backup),
            on_created=link,
        )
    except Exception as exc:
        detail = getattr(exc, "detail", None)
        code = detail.get("code") if isinstance(detail, dict) else None
        if getattr(exc, "status_code", None) == 409 and code in {"disk_ejected", "disk_not_connected", "disk_not_present", "disk_not_present_reactivable"}:
            # Ejected (B25) or unplugged: wait for the disk to be plugged (again).
            run.status = ScheduledBackupRunStatus.WAITING_FOR_DISK
            run.updated_at = now
            db.add(run)
            return
        if getattr(exc, "status_code", None) == 409 and code == update_gate.CODE:
            # Starts once the update is over: its window is extended by that time.
            run.status = ScheduledBackupRunStatus.PENDING
            run.error = "PBO is being updated."
            run.updated_at = now
            db.add(run)
            return
        if getattr(exc, "status_code", None) == 409 and code in {None, "run_active", "storage_busy"}:
            run.status = ScheduledBackupRunStatus.WAITING_FOR_EXTERNAL_BACKUP
            busy = code == "storage_busy"  # direct mode: a vzdump started by Proxmox
            run.error = "A Proxmox backup is writing on this disk." if busy else "Another external backup is already running."
            run.updated_at = now
            db.add(run)
            return
        run.status = ScheduledBackupRunStatus.FAILURE
        run.finished_at = now
        run.error = str(exc)
        event.last_status = run.status.value
        event.last_completed_at = now
        notifications.rotation_missed(_disk_for_serial(db, serial), event.title, disk_label=_serial_label(db, serial), occurrence=str(run.id))
        db.add_all([event, run])
        return

    thread = threading.Thread(target=execute_external_backup_run, args=(backup_run.id,), daemon=True)
    thread.start()


def _sync_linked_backup_state(db: Session, event: ScheduledBackupEvent, run: ScheduledBackupRun, now: datetime) -> None:
    if run.status != ScheduledBackupRunStatus.RUNNING:
        return
    if run.backup_run_id is None:  # its backup run was deleted from the history (B29): result unknown
        run.status = ScheduledBackupRunStatus.CANCELLED
        run.finished_at = now
        db.add(run)
        return
    backup_run = db.get(ExternalBackupRun, run.backup_run_id)
    if backup_run is None:
        return
    if backup_run.status in {BackupRunStatus.PENDING, BackupRunStatus.RUNNING}:
        run.status = ScheduledBackupRunStatus.RUNNING
        run.updated_at = now
        db.add(run)
        return
    if backup_run.status == BackupRunStatus.SUCCESS:
        run.status = ScheduledBackupRunStatus.SUCCESS
    elif backup_run.current_step == CANCELLED_STEP:  # B59: the operator's choice, not a failure
        run.status = ScheduledBackupRunStatus.CANCELLED
    else:
        run.status = ScheduledBackupRunStatus.FAILURE
    run.finished_at = backup_run.finished_at or now
    run.error = backup_run.message if run.status == ScheduledBackupRunStatus.FAILURE else None
    event.last_status = run.status.value
    event.last_completed_at = run.finished_at
    db.add_all([event, run])


def _ensure_run(db: Session, event: ScheduledBackupEvent, occurrence: datetime, now: datetime) -> ScheduledBackupRun:
    existing = db.scalar(
        select(ScheduledBackupRun)
        .where(
            ScheduledBackupRun.event_id == event.id,
            ScheduledBackupRun.scheduled_for == occurrence,
        )
        .limit(1)
    )
    window_ends_at = occurrence + timedelta(minutes=event.window_duration_minutes)
    if existing is not None:
        # Withdrawn by an edit, and planned again (re-enabled, other disk…).
        # A run the operator cancelled stays cancelled.
        if (
            existing.status == ScheduledBackupRunStatus.CANCELLED
            and existing.error == WITHDRAWN_RUN
            and now <= window_ends_at
        ):
            existing.status = ScheduledBackupRunStatus.PENDING
            existing.window_ends_at = window_ends_at
            existing.disk_serial = recurrence.disk_serial_for(event, occurrence)
            existing.disk_seen_at = existing.reminder_sent_at = existing.finished_at = existing.error = None
            existing.updated_at = now
            db.add(existing)
        return existing
    run = ScheduledBackupRun(
        event_id=event.id,
        scheduled_for=occurrence,
        window_starts_at=occurrence,
        window_ends_at=window_ends_at,
        status=ScheduledBackupRunStatus.PENDING,
        disk_serial=recurrence.disk_serial_for(event, occurrence),
        created_at=now,
        updated_at=now,
    )
    db.add(run)
    return run


def _get_present_disk(db: Session, serial: str) -> ExternalDisk | None:
    for disk in db.scalars(select(ExternalDisk).where(ExternalDisk.presence_state == "present")):
        if _disk_matches_event_serial(disk, serial):
            return disk
    return None


def _get_disk_by_serial_identity(db: Session, serial: str) -> ExternalDisk | None:
    exact = db.scalar(select(ExternalDisk).where(ExternalDisk.serial_number == serial).limit(1))
    if exact is not None:
        return exact
    for disk in db.scalars(select(ExternalDisk)):
        if _disk_matches_event_serial(disk, serial):
            return disk
    return None


def _disk_matches_event_serial(disk: ExternalDisk, event_serial: str) -> bool:
    if disk_matches_serial(disk, event_serial):
        return True
    if serials_match(disk.serial_number, event_serial):
        return True
    if disk.reported_serial_number and serials_match(disk.reported_serial_number, event_serial):
        return True
    event_aliases = set(serial_aliases(event_serial))
    disk_aliases = set(disk.serial_aliases or [])
    if disk.canonical_serial_number:
        disk_aliases.add(disk.canonical_serial_number)
    return bool(event_aliases & disk_aliases)


def _external_backup_running(db: Session) -> bool:
    return bool(
        db.scalar(
            select(ExternalBackupRun.id)
            .where(ExternalBackupRun.status.in_([BackupRunStatus.PENDING, BackupRunStatus.RUNNING]))
            .limit(1)
        )
    )


def _can_mark_missed(run: ScheduledBackupRun) -> bool:
    if not get_engine().uses_pbs and run.status == ScheduledBackupRunStatus.WAITING_FOR_EXTERNAL_BACKUP:
        return True  # the other backup lasted longer than the window
    return (
        run.disk_seen_at is None
        and run.backup_run_id is None
        and run.started_at is None
        and run.status
        in {
            ScheduledBackupRunStatus.PENDING,
            ScheduledBackupRunStatus.WAITING_FOR_DISK,
        }
    )


def _get_run_or_raise(db: Session, run_id: int) -> ScheduledBackupRun:
    run = db.get(ScheduledBackupRun, run_id)
    if run is None:
        raise ValueError("Scheduled run not found.")
    return run


def _scheduler_loop(interval_seconds: int) -> None:
    while not _scheduler_stop.wait(max(5, interval_seconds)):
        try:
            scheduler_tick()
        except Exception as exc:
            logger.warning("planning scheduler tick failed: %s", exc)


def _disk_for_serial(db: Session, serial: str) -> ExternalDisk | None:
    return next((item for item in db.scalars(select(ExternalDisk)) if disk_matches_serial(item, serial)), None)


def _local_time(event: ScheduledBackupEvent, moment: datetime) -> str:
    """"14:00" in the planning's time zone (naive datetimes are UTC)."""
    from zoneinfo import ZoneInfo

    aware = moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    try:
        return aware.astimezone(ZoneInfo(event.timezone or "UTC")).strftime("%H:%M")
    except Exception:  # noqa: BLE001
        return aware.strftime("%H:%M UTC")


def _serial_label(db: Session, serial: str) -> str:
    """"Rotation A (WD-123)" in the notifications: the operator's name first."""
    disk = next((item for item in db.scalars(select(ExternalDisk)) if disk_matches_serial(item, serial)), None)
    return f"{disk.display_name} ({serial})" if disk is not None and disk.display_name else serial
