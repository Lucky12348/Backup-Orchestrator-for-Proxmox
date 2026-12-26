"""Phase 8.1: "Skip the next occurrence" cancels exactly one occurrence, and
what the planning menu needs to know (skip date, last run, running first)."""

from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException

from app.api.routes.planning import get_event, skip_next, update_event
from app.models import BackupRunStatus, NotificationDelivery, ScheduledBackupRecurrenceType, ScheduledBackupRunStatus
from app.schemas.planning import ScheduledBackupEventUpdate, ScheduledOccurrenceSkip
from app.services import agenda
from app.services.calendar_feed import build_calendar
from app.services.planning_scheduler import NOT_STARTED_STATUSES, handle_disk_detected

from test_planning_delete import _backup, _disk, _event, _planned, _runs, _tick, started  # noqa: F401 (autouse fixture)

Status = ScheduledBackupRunStatus
DAY = timedelta(days=1)


def _future(db, **overrides):
    return _event(db, start=datetime.utcnow().replace(microsecond=0) + timedelta(hours=3), **overrides)


def _skip(db, event, scheduled_for):
    return skip_next(event.id, ScheduledOccurrenceSkip(scheduled_for=scheduled_for), db)


def test_only_the_next_occurrence_is_skipped(db, started):  # noqa: F811
    disk = _disk(db)
    event = _future(db)
    first = event.window_starts_at
    before = get_event(event.id, db)
    assert (before.next_occurrence_at, before.skip_occurrence_at) == (first, first)
    # As sent by the UI: ISO, UTC.
    after = skip_next(event.id, ScheduledOccurrenceSkip(scheduled_for=first.isoformat() + "Z"), db)
    assert after.enabled and (after.next_occurrence_at, after.skip_occurrence_at) == (first + DAY, first + DAY)

    now = first + timedelta(minutes=1)
    _tick(db, now)
    handle_disk_detected(db, disk, now)
    db.expire_all()
    assert started == []  # neither a backup nor a reminder
    assert [run.status for run in _runs(db, event)][:1] == [Status.CANCELLED]
    _tick(db, now + DAY)
    assert disk.id in started  # the following one starts


@pytest.mark.parametrize("status", NOT_STARTED_STATUSES)
def test_the_occurrence_waiting_now_is_the_one_skipped(db, started, status):  # noqa: F811
    disk = _disk(db)
    event = _event(db)
    run = _planned(db, event, status)
    read = get_event(event.id, db)
    assert read.skip_occurrence_at == event.window_starts_at
    assert read.next_occurrence_at == event.window_starts_at + DAY
    _skip(db, event, event.window_starts_at)
    _tick(db)
    handle_disk_detected(db, disk)
    db.expire_all()
    assert run.status == Status.CANCELLED and run.error is None and disk.id not in started
    assert get_event(event.id, db).skip_occurrence_at == event.window_starts_at + DAY


@pytest.mark.parametrize("status", [Status.RUNNING, Status.SUCCESS, Status.FAILURE, Status.MISSED, Status.CANCELLED])
def test_an_occurrence_started_or_over_is_left_alone(db, status):
    disk = _disk(db)
    event = _event(db)
    backup = _backup(db, disk.id) if status == Status.RUNNING else None
    run = _planned(db, event, status, backup_run_id=backup.id if backup else None)
    following = event.window_starts_at + DAY
    assert get_event(event.id, db).skip_occurrence_at == following
    _skip(db, event, following)
    db.expire_all()
    assert run.status == status


def test_a_double_click_does_not_skip_two_occurrences(db):
    event = _future(db)
    _skip(db, event, event.window_starts_at)
    with pytest.raises(HTTPException) as raised:
        _skip(db, event, event.window_starts_at)
    assert raised.value.status_code == 409 and raised.value.detail["code"] == "planning_occurrence_changed"
    assert len(_runs(db, event)) == 1


@pytest.mark.parametrize("overrides", [{"enabled": False}, {"recurrence_type": ScheduledBackupRecurrenceType.ONCE}])
def test_nothing_to_skip(db, overrides):
    event = _event(db, start=datetime.utcnow() - timedelta(days=3), **overrides)
    assert get_event(event.id, db).skip_occurrence_at is None
    with pytest.raises(HTTPException) as raised:
        _skip(db, event, event.window_starts_at)
    assert raised.value.status_code == 409 and raised.value.detail["code"] == "planning_nothing_to_skip"


def test_a_skipped_occurrence_stays_skipped_after_an_edit_or_a_pause(db):
    event = _future(db)
    first = event.window_starts_at
    _skip(db, event, first)
    for change in ({"title": "x"}, {"enabled": False}, {"enabled": True}, {"window_duration_minutes": 240}):
        update_event(event.id, ScheduledBackupEventUpdate(**change), db)
        _tick(db)
    db.expire_all()
    assert _runs(db, event)[0].status == Status.CANCELLED
    assert get_event(event.id, db).next_occurrence_at == first + DAY


def test_an_occurrence_withdrawn_by_an_edit_can_still_be_skipped(db):
    """Withdrawn = planned again by the scheduler, so not over."""
    event = _future(db)
    _tick(db)
    update_event(event.id, ScheduledBackupEventUpdate(enabled=False), db)
    update_event(event.id, ScheduledBackupEventUpdate(enabled=True), db)
    _skip(db, event, event.window_starts_at)
    _tick(db)
    db.expire_all()
    assert _runs(db, event)[0].status == Status.CANCELLED


def test_the_rotation_keeps_its_order(db):
    event = _future(db, rotation_disk_serials=["WD-A", "WD-B"])
    _skip(db, event, event.window_starts_at)
    _tick(db, event.window_starts_at + timedelta(hours=12))
    assert [run.disk_serial for run in _runs(db, event)] == ["WD-A", "WD-B"]


def test_the_reminder_still_held_is_not_sent(db):
    event = _event(db)
    _planned(db, event, reminder_sent_at=datetime.utcnow())
    held = NotificationDelivery(
        channel_id=1, channel_name="c", event="disk_to_plug", level="info", title="t", body="b", status="pending",
        dedup_key=f"disk_to_plug:{event.id}:{event.window_starts_at.isoformat()}:1", created_at=datetime.utcnow(),
    )
    db.add(held)
    db.commit()
    _skip(db, event, event.window_starts_at)
    db.expire_all()
    assert held.status == "cancelled"


def test_the_calendar_and_the_ical_feed_know_it(db):
    event = _future(db, timezone="Europe/Paris")
    first = event.window_starts_at
    _skip(db, event, first)
    now = datetime.utcnow()
    items, _ = agenda.planned_items(db, now, now + timedelta(days=2), now, [])
    assert [(item["scheduled_for"], item["status"]) for item in items] == [
        (first.isoformat() + "Z", "cancelled"),
        ((first + DAY).isoformat() + "Z", "planned"),
    ]
    feed = build_calendar(db)
    start = next(line for line in feed.splitlines() if line.startswith("DTSTART;"))
    assert start.replace("DTSTART", "EXDATE") in feed.splitlines()


def test_a_single_planning_skipped_leaves_the_ical_feed(db):
    event = _future(db, recurrence_type=ScheduledBackupRecurrenceType.ONCE)
    assert "BEGIN:VEVENT" in build_calendar(db)
    _skip(db, event, event.window_starts_at)
    assert "BEGIN:VEVENT" not in build_calendar(db)


def test_last_run_and_a_running_backup_comes_first(db):
    disk = _disk(db)
    event = _event(db)
    assert get_event(event.id, db).last_backup_run_id is None
    old, new = _backup(db, disk.id, BackupRunStatus.SUCCESS), _backup(db, disk.id)
    now = datetime.utcnow()
    _planned(db, event, Status.WAITING_FOR_DISK)
    _planned(db, event, Status.RUNNING, scheduled_for=now, window_starts_at=now, backup_run_id=new.id, started_at=now)
    _planned(db, event, Status.SUCCESS, scheduled_for=now - DAY, backup_run_id=old.id, started_at=now - DAY)
    read = get_event(event.id, db)
    assert read.last_backup_run_id == new.id
    assert read.active_run.status == Status.RUNNING


def test_skip_through_the_api(client, session_factory):
    with session_factory() as db:
        event = _future(db)
        event_id = event.id
    url = f"/api/v1/planning/events/{event_id}"
    assert client.post(f"{url}/skip", json={"scheduled_for": "2026-01-01T00:00:00Z"}).status_code == 401
    client.post("/api/v1/setup/admin", json={"username": "admin", "password": "correct horse battery"})
    first = client.get(url).json()["skip_occurrence_at"]
    response = client.post(f"{url}/skip", json={"scheduled_for": first})
    assert response.status_code == 200 and response.json()["skip_occurrence_at"] > first
    refused = client.post(f"{url}/skip", json={"scheduled_for": first})
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "planning_occurrence_changed"


# --- the disk expected next -------------------------------------------------------------
def _calendar(db, event):
    """(date, disk) of the open occurrences, as the calendar shows them."""
    start = datetime.utcnow()
    items, _ = agenda.planned_items(db, start, start + timedelta(days=12), start, [])
    return [(item["scheduled_for"], item["disk_serial"]) for item in items if item["event_id"] == event.id and item["status"] == "planned"]


def _check_next(db, event, expected):
    """The planning says the same as the calendar: its next disk, then the next date of each."""
    read = get_event(event.id, db)
    seen, dates = _calendar(db, event), {}
    for at, serial in seen:
        dates.setdefault(serial, at)
    assert (agenda._iso(read.next_occurrence_at), read.next_disk_serial) == seen[0]
    assert {item.disk_serial: agenda._iso(item.scheduled_for) for item in read.upcoming_disks} == dates
    assert [item.disk_serial for item in read.upcoming_disks] == expected


@pytest.mark.parametrize("serials", [["A", "B"], ["A", "B", "C"]])
def test_the_next_disk_follows_the_rotation(db, serials):
    size = len(serials)
    for past in range(size + 1):
        start = datetime.utcnow().replace(microsecond=0) + timedelta(hours=3) - past * DAY
        event = _event(db, start=start, disk_serial="A", rotation_disk_serials=serials)
        _check_next(db, event, [serials[(past + step) % size] for step in range(size)])


@pytest.mark.parametrize("serials", [["A", "B"], ["A", "B", "C"]])
def test_the_next_disk_after_a_skipped_date(db, serials):
    event = _future(db, disk_serial="A", rotation_disk_serials=serials)
    first = event.window_starts_at
    _skip(db, event, first)
    # The order does not move: the skipped disk waits for its next turn.
    _check_next(db, event, [*serials[1:], "A"])
    assert get_event(event.id, db).upcoming_disks[-1].scheduled_for == first + len(serials) * DAY


@pytest.mark.parametrize("serials", [["A", "B"], ["A", "B", "C"]])
def test_the_next_disk_after_the_planning_is_moved(db, serials):
    event = _future(db, disk_serial="A", rotation_disk_serials=serials)
    _tick(db)
    moved = event.window_starts_at - DAY + timedelta(hours=2)
    update_event(event.id, ScheduledBackupEventUpdate(window_starts_at=moved), db)
    db.expire_all()
    _check_next(db, event, [*serials[1:], "A"])
    update_event(event.id, ScheduledBackupEventUpdate(rotation_disk_serials=serials[::-1]), db)
    db.expire_all()
    _check_next(db, event, [*serials[::-1][1:], serials[-1]])


def test_the_disk_of_a_planned_run_wins_everywhere(db):
    event = _future(db, disk_serial="A", rotation_disk_serials=["A", "B"])
    _tick(db)
    run = _runs(db, event)[0]
    run.disk_serial = "B"
    db.commit()
    assert get_event(event.id, db).next_disk_serial == "B"
    assert _calendar(db, event)[0][1] == "B"


def test_the_reminder_names_the_next_disk(db, monkeypatch):
    from app.services import planning_scheduler

    named = []
    monkeypatch.setattr(planning_scheduler.notifications, "disk_to_plug", lambda *args, disk_label, **kwargs: named.append(disk_label))
    start = datetime.utcnow().replace(microsecond=0) + timedelta(minutes=5) - DAY
    event = _event(db, start=start, disk_serial="A", rotation_disk_serials=["A", "B", "C"], notify_before_minutes=10, window_duration_minutes=30)
    expected = get_event(event.id, db).next_disk_serial
    _tick(db)
    assert named[-1] == expected == "B"
