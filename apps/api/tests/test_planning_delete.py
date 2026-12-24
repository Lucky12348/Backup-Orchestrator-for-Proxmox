"""B58: deleting, disabling or rescheduling a planning takes its waiting runs
with it; only a running backup prevents the deletion."""

from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.routes.planning import confirm_run, delete_event, update_event
from app.models import (
    BackupRunStatus,
    ExternalBackupMode,
    ExternalBackupRun,
    ExternalDisk,
    NotificationDelivery,
    ScheduledBackupEvent,
    ScheduledBackupRecurrenceType,
    ScheduledBackupRun,
    ScheduledBackupRunStatus,
    ScheduledBackupStartMode,
)
from app.models.scheduled_backup import WITHDRAWN_RUN
from app.schemas.planning import ScheduledBackupEventUpdate
from app.services import agenda, planning_scheduler
from app.services.planning_scheduler import (
    NOT_STARTED_STATUSES,
    cancel_planning_run,
    create_due_runs,
    handle_disk_detected,
    process_runs,
)

Status = ScheduledBackupRunStatus
FINAL = (Status.SUCCESS, Status.FAILURE, Status.MISSED, Status.CANCELLED)


@pytest.fixture(autouse=True)
def started():
    """Backups that would really start, and notifications sent."""
    calls = []

    def _run_external_backup(db, disk_id, **kwargs):
        calls.append(disk_id)
        return _backup(db, disk_id)

    with (
        patch.object(planning_scheduler, "run_external_backup", _run_external_backup),
        patch.object(planning_scheduler, "execute_external_backup_run", lambda run_id: None),
        patch("app.services.notifications.emit", lambda event, **kwargs: calls.append(event)),
    ):
        yield calls


def _disk(db, serial="WD-A"):
    disk = ExternalDisk(
        serial_number=serial, display_name=serial, capacity_gb=1000, connected=True, dedicated_backup_disk=True,
        allow_existing_data=False, trusted=True, reserved_capacity_gb=0, source="agent", active=True, pbs_visible=False,
        prepared_as_pbs_datastore=True, presence_state="present",
    )
    db.add(disk)
    db.commit()
    return disk


def _backup(db, disk_id, status=BackupRunStatus.RUNNING, step=None):
    now = datetime.utcnow()
    run = ExternalBackupRun(
        disk_id=disk_id, status=status, started_at=now, target_path="/mnt", datastore_name="main", current_step=step,
        mode=ExternalBackupMode.DEDICATED, created_at=now,
    )
    db.add(run)
    db.commit()
    return run


def _event(db, start=None, **overrides):
    """A daily planning whose window opened 30 minutes ago."""
    now = datetime.utcnow().replace(microsecond=0)
    values = {
        "title": "Rotation", "enabled": True, "disk_serial": "WD-A", "datastore": "main",
        "recurrence_type": ScheduledBackupRecurrenceType.DAILY, "timezone": "UTC",
        "window_starts_at": start or now - timedelta(minutes=30), "window_duration_minutes": 120, "notify_before_minutes": 60,
        "start_mode": ScheduledBackupStartMode.AUTO_ON_DISK_DETECTED, "auto_eject_after_success": False,
        "created_at": now - timedelta(days=2), "updated_at": now - timedelta(days=2),
    }
    event = ScheduledBackupEvent(**{**values, **overrides})
    db.add(event)
    db.commit()
    return event


def _planned(db, event, status=Status.PENDING, **overrides):
    start = event.window_starts_at
    run = ScheduledBackupRun(
        event_id=event.id, scheduled_for=start, window_starts_at=start, window_ends_at=start + timedelta(minutes=event.window_duration_minutes),
        status=status, disk_serial=event.disk_serial, created_at=start, updated_at=start,
    )
    for key, value in overrides.items():
        setattr(run, key, value)
    db.add(run)
    db.commit()
    return run


def _runs(db, event):
    return list(db.scalars(select(ScheduledBackupRun).where(ScheduledBackupRun.event_id == event.id).order_by(ScheduledBackupRun.scheduled_for)))


def _tick(db, now=None):
    now = now or datetime.utcnow()
    create_due_runs(db, now)
    process_runs(db, now)


# --- Deletion --------------------------------------------------------------------------


@pytest.mark.parametrize("status", NOT_STARTED_STATUSES)
def test_delete_cancels_a_run_that_has_not_started(db, started, status):
    disk = _disk(db)
    event = _event(db)
    run = _planned(db, event, status)
    delete_event(event.id, db)
    db.expire_all()
    assert event.deleted_at is not None and event.enabled is False
    assert run.status == Status.CANCELLED and run.finished_at is not None
    # Nothing left: no backup, no reminder, no "missed" alert, plugged in or not.
    _tick(db)
    handle_disk_detected(db, disk)
    _tick(db, datetime.utcnow() + timedelta(days=1))
    assert started == [] and len(_runs(db, event)) == 1


@pytest.mark.parametrize("status", FINAL)
def test_delete_leaves_finished_runs_alone(db, status):
    event = _event(db)
    run = _planned(db, event, status)
    delete_event(event.id, db)
    db.expire_all()
    assert event.deleted_at is not None and run.status == status and run.error is None


def test_only_a_running_backup_prevents_the_deletion(db):
    disk = _disk(db)
    event = _event(db)
    backup = _backup(db, disk.id)
    running = _planned(db, event, Status.RUNNING, backup_run_id=backup.id)
    waiting = _planned(db, event, scheduled_for=event.window_starts_at + timedelta(days=1))
    with pytest.raises(HTTPException) as raised:
        delete_event(event.id, db)
    assert raised.value.status_code == 409
    assert raised.value.detail["code"] == "planning_run_active" and raised.value.detail["run_id"] == backup.id
    db.expire_all()
    assert (event.deleted_at, event.enabled) == (None, True)  # refused as a whole
    assert (running.status, waiting.status) == (Status.RUNNING, Status.PENDING)


@pytest.mark.parametrize(
    ("backup_status", "step", "expected"),
    [
        (BackupRunStatus.SUCCESS, None, Status.SUCCESS),
        (BackupRunStatus.FAILED, "sync_job", Status.FAILURE),
        (BackupRunStatus.FAILED, "cancelled", Status.CANCELLED),
    ],
)
def test_a_backup_finished_since_the_last_tick_does_not_block(db, backup_status, step, expected):
    disk = _disk(db)
    event = _event(db)
    run = _planned(db, event, Status.RUNNING, backup_run_id=_backup(db, disk.id, backup_status, step).id)
    delete_event(event.id, db)
    db.expire_all()
    assert event.deleted_at is not None and run.status == expected


def test_a_run_whose_backup_was_deleted_from_the_history_does_not_block(db):
    event = _event(db)
    _planned(db, event, Status.RUNNING)
    delete_event(event.id, db)
    db.expire_all()
    assert event.deleted_at is not None


def test_409_through_the_api(client, session_factory):
    client.post("/api/v1/setup/admin", json={"username": "admin", "password": "correct horse battery"})
    with session_factory() as db:
        disk = _disk(db)
        event = _event(db)
        backup = _backup(db, disk.id)
        _planned(db, event, Status.RUNNING, backup_run_id=backup.id)
        event_id, backup_id = event.id, backup.id
    response = client.delete(f"/api/v1/planning/events/{event_id}")
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "planning_run_active" and response.json()["detail"]["run_id"] == backup_id


def test_a_reminder_still_held_is_not_sent(db):
    event = _event(db)
    run = _planned(db, event, reminder_sent_at=datetime.utcnow())

    def delivery(key, status):
        now = datetime.utcnow()
        item = NotificationDelivery(
            channel_id=1, channel_name="c", event="disk_to_plug", level="info", dedup_key=key, title="t", body="b", status=status, created_at=now
        )
        db.add(item)
        return item

    occurrence = f"disk_to_plug:{event.id}:{run.scheduled_for.isoformat()}:1"
    held, digest, sent = delivery(occurrence, "pending"), delivery(occurrence, "digest"), delivery(occurrence, "sent")
    other = delivery(f"disk_to_plug:{event.id + 10}:{run.scheduled_for.isoformat()}:1", "pending")
    db.commit()
    delete_event(event.id, db)
    db.expire_all()
    assert [item.status for item in (held, digest, sent, other)] == ["cancelled", "cancelled", "sent", "pending"]


# --- Disabled ---------------------------------------------------------------------------


@pytest.mark.parametrize("status", NOT_STARTED_STATUSES)
def test_disable_withdraws_the_run_and_enable_plans_it_again(db, started, status):
    disk = _disk(db)
    event = _event(db)
    run = _planned(db, event, status)
    update_event(event.id, ScheduledBackupEventUpdate(enabled=False), db)
    _tick(db)
    handle_disk_detected(db, disk)
    db.expire_all()
    assert run.status == Status.CANCELLED and started == []
    update_event(event.id, ScheduledBackupEventUpdate(enabled=True), db)
    db.expire_all()
    assert run.status == Status.PENDING and run.error is None
    _tick(db)
    assert disk.id in started  # the window is still open: this run is for now


def test_enabling_after_the_window_does_not_report_a_missed_run(db, started):
    event = _event(db, start=datetime.utcnow() - timedelta(hours=5), enabled=False)
    update_event(event.id, ScheduledBackupEventUpdate(enabled=True), db)
    _tick(db)
    assert "rotation_missed" not in started
    assert Status.MISSED not in {run.status for run in _runs(db, event)}


def test_a_running_backup_of_a_disabled_planning_still_ends(db):
    disk = _disk(db)
    event = _event(db)
    backup = _backup(db, disk.id)
    run = _planned(db, event, Status.RUNNING, backup_run_id=backup.id)
    update_event(event.id, ScheduledBackupEventUpdate(enabled=False), db)
    db.expire_all()
    assert run.status == Status.RUNNING  # not touched by the edit
    backup.status = BackupRunStatus.SUCCESS
    db.commit()
    process_runs(db, datetime.utcnow())
    db.expire_all()
    assert run.status == Status.SUCCESS


def test_runs_left_by_an_older_version_are_withdrawn(db, started):
    """Plannings disabled or deleted before B58 kept their waiting run."""
    _disk(db)
    disabled, deleted = _event(db, enabled=False), _event(db, deleted_at=datetime.utcnow())
    runs = [_planned(db, disabled, Status.WAITING_FOR_CONFIRMATION), _planned(db, deleted, Status.WAITING_FOR_DISK)]
    with pytest.raises(HTTPException) as raised:
        confirm_run(runs[0].id, db)
    assert raised.value.detail["code"] == "planning_run_not_waiting"
    process_runs(db, datetime.utcnow())
    db.expire_all()
    assert [run.status for run in runs] == [Status.CANCELLED] * 2 and started == []


# --- Rescheduled ------------------------------------------------------------------------


def test_moving_the_schedule_drops_the_old_occurrence(db, started):
    disk = _disk(db)
    event = _event(db)
    old = _planned(db, event, Status.WAITING_FOR_DISK)
    later = event.window_starts_at + timedelta(hours=6)
    update_event(event.id, ScheduledBackupEventUpdate(window_starts_at=later), db)
    handle_disk_detected(db, disk)
    _tick(db)
    db.expire_all()
    assert old.status == Status.CANCELLED and old.error == WITHDRAWN_RUN and started == []
    assert [run.scheduled_for for run in _runs(db, event) if run.status == Status.PENDING] == [later]
    # The calendar shows the new time only.
    now = datetime.utcnow()
    items, _ = agenda.planned_items(db, now - timedelta(hours=12), now + timedelta(hours=12), now, [disk])
    assert [item["scheduled_for"] for item in items] == [later.isoformat() + "Z"]


def test_changing_the_disk_keeps_the_occurrence_with_the_new_disk(db, started):
    old_disk = _disk(db)
    event = _event(db)
    run = _planned(db, event, Status.WAITING_FOR_DISK)
    update_event(event.id, ScheduledBackupEventUpdate(disk_serial="WD-B"), db)
    handle_disk_detected(db, old_disk)
    _tick(db)
    db.expire_all()
    assert run.disk_serial == "WD-B" and run.status == Status.WAITING_FOR_DISK
    assert old_disk.id not in started


def test_an_edit_that_does_not_move_the_schedule_keeps_the_run(db):
    event = _event(db)
    run = _planned(db, event, Status.WAITING_FOR_CONFIRMATION)
    # The form sends the whole planning, with the same start in ISO/UTC.
    same_start = event.window_starts_at.isoformat() + "Z"
    update_event(event.id, ScheduledBackupEventUpdate(title="New name", window_starts_at=same_start, disk_serial="WD-A"), db)
    db.expire_all()
    assert run.status == Status.WAITING_FOR_CONFIRMATION


def test_a_run_cancelled_by_the_operator_is_not_planned_again(db):
    event = _event(db)
    run = _planned(db, event)
    cancel_planning_run(db, run.id)
    update_event(event.id, ScheduledBackupEventUpdate(window_duration_minutes=240), db)
    _tick(db)
    db.expire_all()
    assert run.status == Status.CANCELLED


def test_agenda_shows_a_cancelled_backup_as_cancelled(db):
    """B59: planned or manual, never "failed"."""
    disk = _disk(db)
    event = _event(db)
    _planned(db, event, Status.CANCELLED, backup_run_id=_backup(db, disk.id, BackupRunStatus.FAILED, "cancelled").id)
    _backup(db, disk.id, BackupRunStatus.FAILED, "cancelled")
    now = datetime.utcnow()
    items = agenda.build_agenda(db, now - timedelta(hours=2), now + timedelta(hours=2), include_proxmox=False, zone_name="UTC")["items"]
    assert [item["status"] for item in items] == ["cancelled", "cancelled"]
