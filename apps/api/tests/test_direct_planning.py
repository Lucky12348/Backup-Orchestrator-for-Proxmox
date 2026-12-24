"""Phase 8.4.1, BACKUP_MODE=direct: the plannings start backups. Same rules as in
PBS mode (test_planning_events.py, test_planning_skip.py); here, what is special to
a disk that stays on the Proxmox host, and the restarts of PBO."""

from datetime import datetime, timedelta

import pytest
from test_direct_backup import STORAGE, PboStops, _die, _get, _state, vzd  # noqa: F401 - fixtures
from test_direct_mode import _eject_and_replug, _read, host, web  # noqa: F401 - fixtures
from test_direct_verify_retention import _history, _keep

from app.models import (
    ExternalBackupRun,
    ExternalDisk,
    ScheduledBackupEvent,
    ScheduledBackupRecurrenceType,
    ScheduledBackupRun,
    ScheduledBackupRunStatus,
    ScheduledBackupStartMode,
)
from app.services import direct_backup, planning_scheduler
from app.services.run_log import run_kind


class _AtOnce:
    """The thread of a run, run at once."""

    def __init__(self, target, args=(), **_):
        self.work = lambda: target(*args)

    def start(self):
        self.work()


@pytest.fixture
def planned(monkeypatch, session_factory, vzd):  # noqa: F811
    """Creates a daily planning, due in five minutes; returns the present time."""
    monkeypatch.setattr(planning_scheduler.threading, "Thread", _AtOnce)
    now = datetime.utcnow().replace(microsecond=0)

    def create(**values) -> datetime:
        with session_factory() as db:
            db.add(ScheduledBackupEvent(**{
                "title": "Rotation", "enabled": True, "disk_serial": db.get(ExternalDisk, 1).serial_number, "datastore": "pve1", "timezone": "UTC",
                "recurrence_type": ScheduledBackupRecurrenceType.DAILY, "recurrence_config": {"interval": 1}, "window_starts_at": now + timedelta(minutes=5),
                "window_duration_minutes": 60, "notify_before_minutes": 0, "start_mode": ScheduledBackupStartMode.AUTO_ON_DISK_DETECTED,
                "created_at": now, "updated_at": now, **values,
            }))  # fmt: skip
            db.commit()
        return now

    return create


@pytest.fixture
def tick(session_factory):
    def tick(now) -> list[tuple[str, str | None]]:
        with session_factory() as db:
            planning_scheduler.create_due_runs(db, now)
            planning_scheduler.process_runs(db, now)
            due = db.query(ScheduledBackupRun).filter(ScheduledBackupRun.scheduled_for <= now).order_by(ScheduledBackupRun.id)
            return [(run.status.value, run.error) for run in due]

    return tick


@pytest.fixture
def backups(session_factory):
    def backups() -> list[tuple[int, str]]:
        with session_factory() as db:
            disk = db.get(ExternalDisk, 1)
            return [(run.id, run.status.value) for run in db.query(ExternalBackupRun).order_by(ExternalBackupRun.id) if run_kind(run, disk) == "backup"]

    return backups


def _plug(session_factory, connected: bool) -> None:
    with session_factory() as db:
        disk = db.get(ExternalDisk, 1)
        disk.connected, disk.presence_state = connected, "present" if connected else "absent"
        db.commit()


def _minutes(now, minutes):
    return now + timedelta(minutes=minutes)


def test_a_planning_opens_the_disk_copies_verifies_and_ejects(web, host, planned, tick, backups, session_factory):  # noqa: F811
    _eject_and_replug(web, session_factory)
    names = _history(session_factory, host, 2, 1, guests=["vm/100"])
    _keep(web, 1)
    now = planned(vm_groups=["vm/100"], verify_after_backup=True, auto_eject_after_success=True)
    assert tick(now) == [] and not host.mounted
    tick(_minutes(now, 6))
    ((run_id, status),) = backups()
    run = _get(web, run_id)
    assert status == "success" and _state(run) == ["vm/100 done"] and run["machines"][0]["verify_result"] == "ok"
    assert set(host.pve.deleted()) == set(names["vm/100"])
    assert not host.mounted and _read(web)["status"] == "ejected"
    assert tick(_minutes(now, 8)) == [("success", None)]
    # Ejected but still plugged in: not opened again before the next plug.
    states = tick(_minutes(now, 24 * 60 + 6))
    assert len(backups()) == 1 and states[-1][0] == "waiting_for_disk" and not host.mounted


def test_the_disk_is_plugged_in_during_the_window(web, host, planned, tick, backups, session_factory):  # noqa: F811
    _eject_and_replug(web, session_factory)
    now = planned()
    _plug(session_factory, False)
    assert tick(_minutes(now, 6))[0][0] == "waiting_for_disk"
    _plug(session_factory, True)
    with session_factory() as db:
        planning_scheduler.handle_disk_detected(db, db.get(ExternalDisk, 1), _minutes(now, 20))
    assert [status for _, status in backups()] == ["success"] and host.mounted


def test_a_disk_never_plugged_in_is_a_missed_date(planned, tick, backups, session_factory):
    now = planned()
    _plug(session_factory, False)
    tick(_minutes(now, 6))
    assert [status for status, _ in tick(_minutes(now, 70))] == ["missed"] and backups() == []


def test_skip_start_now_and_confirm(web, planned, tick, backups, session_factory):  # noqa: F811
    now = planned(start_mode=ScheduledBackupStartMode.MANUAL_CONFIRMATION)
    event = web.get("/api/v1/planning/events").json()[0]
    path = f"/api/v1/planning/events/{event['id']}"
    assert web.post(f"{path}/skip", json={"scheduled_for": event["skip_occurrence_at"]}).status_code == 200
    assert tick(_minutes(now, 6))[0][0] == "cancelled" and backups() == []
    assert web.post(f"{path}/run-now").status_code == 200
    assert [status for _, status in backups()] == ["success"]
    with session_factory() as db:
        waiting = ScheduledBackupRun(event_id=event["id"], scheduled_for=now, window_starts_at=now, window_ends_at=_minutes(now, 60),
                                     status=ScheduledBackupRunStatus.WAITING_FOR_CONFIRMATION, created_at=now, updated_at=now)  # fmt: skip
        db.add(waiting)
        db.commit()
        waiting_id = waiting.id
    assert web.post(f"/api/v1/planning/runs/{waiting_id}/confirm").status_code == 200
    assert [status for _, status in backups()] == ["success"] * 2


def test_the_automatic_eject_is_accepted_for_a_disk_kept_on_the_host(web, planned, session_factory):  # noqa: F811
    with session_factory() as db:  # what a disk that PBS never saw looks like
        disk = db.get(ExternalDisk, 1)
        disk.dedicated_backup_disk = disk.prepared_as_pbs_datastore = False
        disk.pbs_datastore_name = None
        db.commit()
    body = {
        "title": "Eject", "disk_serial": _read(web)["serial_number"], "datastore": "pve1", "recurrence_type": "daily", "window_starts_at": "2030-01-01T10:00:00Z",
        "window_duration_minutes": 60, "start_mode": "auto_on_disk_detected", "auto_eject_after_success": True, "verify_after_backup": True, "vm_groups": ["ct/101"],
    }  # fmt: skip
    created = web.post("/api/v1/planning/events", json=body)
    assert created.status_code in (200, 201), created.json()
    assert created.json()["auto_eject_after_success"] and created.json()["verify_after_backup"] and created.json()["vm_groups"] == ["ct/101"]


def test_the_plannings_of_an_earlier_version_do_not_start_all_at_once(host, planned, tick, backups, session_factory):  # noqa: F811
    now = datetime.utcnow().replace(microsecond=0)
    planned(window_starts_at=now - timedelta(days=3, minutes=10), window_duration_minutes=240)
    planned(title="Once", window_starts_at=now - timedelta(minutes=30), recurrence_type=ScheduledBackupRecurrenceType.ONCE, recurrence_config={})
    with session_factory() as db:
        planning_scheduler.open_direct_plannings(db, now)
    tick(now)
    tick(_minutes(now, 5))
    assert backups() == []
    with session_factory() as db:  # only once: a later restart catches up as in PBS mode
        planning_scheduler.open_direct_plannings(db, now + timedelta(days=1))
    tick(now + timedelta(days=1))
    assert len(backups()) == 1


@pytest.mark.parametrize("when", ["before", "during", "after"])
def test_pbo_restarts_around_the_time(planned, tick, backups, vzd, session_factory, when):  # noqa: F811
    now = planned()
    if when == "before":  # stopped before, started again 20 minutes late
        tick(now)
        tick(_minutes(now, 25))
    elif when == "during":
        vzd.at = {("vm/100", 2): _die}
        with pytest.raises(PboStops):
            tick(_minutes(now, 6))
        tick(_minutes(now, 7))  # the scheduler may look before the run is taken over
        assert len(backups()) == 1 and len(direct_backup.resume_runs(session_factory)) == 1
    else:
        tick(_minutes(now, 6))
    for minutes in (30, 31, 90):
        tick(_minutes(now, minutes))
    assert [status for _, status in backups()] == ["success"] and len(vzd.seen) == 3
    assert tick(_minutes(now, 91)) == [("success", None)]


def test_pbo_stops_between_the_backup_and_its_thread(planned, tick, backups, vzd, session_factory, monkeypatch):  # noqa: F811
    """The planned run already knows its backup: no second one."""
    now = planned()
    monkeypatch.setattr(planning_scheduler.threading, "Thread", lambda **_: _die())
    with pytest.raises(PboStops):
        tick(_minutes(now, 6))
    monkeypatch.setattr(planning_scheduler.threading, "Thread", _AtOnce)
    tick(_minutes(now, 7))
    direct_backup.resume_runs(session_factory)
    tick(_minutes(now, 8))
    assert [status for _, status in backups()] == ["success"] and len(vzd.seen) == 3


def test_two_plannings_at_the_same_time_follow_each_other(planned, tick, vzd, monkeypatch):  # noqa: F811
    waiting: list[_AtOnce] = []

    class Later(_AtOnce):
        def start(self):
            waiting.append(self)

    now = planned(vm_groups=["vm/100"])
    planned(title="Second", vm_groups=["vm/102"])
    monkeypatch.setattr(planning_scheduler.threading, "Thread", Later)
    states = tick(_minutes(now, 6))
    assert sorted(status for status, _ in states) == ["running", "waiting_for_external_backup"] and len(waiting) == 1
    waiting.pop().work()
    tick(_minutes(now, 7))
    assert len(waiting) == 1
    waiting.pop().work()
    assert [data["vmid"] for data in vzd.seen] == ["100", "102"]
    assert tick(_minutes(now, 8)) == [("success", None)] * 2


@pytest.mark.parametrize("ends", [True, False])
def test_a_backup_started_by_proxmox_makes_the_planning_wait(host, planned, tick, backups, vzd, ends):  # noqa: F811
    now = planned()
    task = host.pve.tasks[vzd.start("102", STORAGE, user="root@pam")]
    task["log"] = [f"INFO: starting new backup job: vzdump 102 --storage {STORAGE}"]
    status, error = tick(_minutes(now, 6))[0]
    assert status == "waiting_for_external_backup" and "Proxmox" in error and backups() == []
    if ends:
        task["status"], task["exitstatus"] = "stopped", "OK"
        tick(_minutes(now, 7))
        assert [status for _, status in backups()] == ["success"]
    else:  # longer than the window
        assert tick(_minutes(now, 70))[0][0] == "missed" and backups() == []
