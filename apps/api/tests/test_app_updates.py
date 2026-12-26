"""Updates of PBO from its UI: the gate, the signal to root, what root answers,
the automatic slot. Root is played here by files in a temporary directory; the
script itself is tested by scripts/ci/test-update.sh."""

import json
import os
import subprocess
import sys
import threading
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, make_url, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.core import versions
from app.core.config import Settings
from app.models import (
    ActivityEvent,
    AppUpdate,
    BackupRunStatus,
    DirectDisk,
    ExternalBackupMode,
    ExternalBackupRun,
    ExternalDisk,
    InboxItem,
    ScheduledBackupEvent,
    ScheduledBackupRecurrenceType,
    ScheduledBackupRun,
    ScheduledBackupRunStatus,
    ScheduledBackupStartMode,
)
from app.services import about, app_updates, notification_engine, planning_scheduler, update_gate
from app.services.external_backups import run_external_backup

ADMIN = {"username": "admin", "password": "correct-horse-battery"}


def release(tag, body="", **values):
    return {"tag_name": tag, "draft": False, "prerelease": False, "html_url": f"https://github.com/x/{tag}", "published_at": "2026-12-26T10:00:00Z", "body": body, **values}


@pytest.fixture
def pbo(tmp_path, monkeypatch, session_factory):
    """PBO v1.0.0 with v1.1.0 published, the units of root in place."""

    class Pbo:
        settings = Settings(data_dir=str(tmp_path / "data"), update_channel="stable")
        installed = "v1.0.0"
        latest = {"version": "v1.1.0", "url": "https://x", "published_at": None, "prerelease": False, "notes": "News", "notes_truncated": False}
        request_file = tmp_path / "data" / "update-request"

        def root_says(self, state, *, to="v1.1.0", code="", message="", started=None, alive=True, step="python"):
            pid = os.getpid()
            (tmp_path / "proc" / str(pid)).mkdir(parents=True, exist_ok=True)
            (tmp_path / "proc" / str(pid) / "stat").write_text(f"{pid} (pbo update) " + " ".join(["S", *["0"] * 18, "77" if alive else "78"]), encoding="utf-8")
            (tmp_path / "root").mkdir(exist_ok=True)
            started = started or datetime.utcnow()
            data = {"state": state, "step": step, "from": "v1.0.0", "to": to, "code": code, "message": message, "started_at": started.strftime("%Y-%m-%dT%H:%M:%SZ"), "pid": pid, "pid_start": "77"}
            (tmp_path / "root" / "status.json").write_text(json.dumps(data), encoding="utf-8")

    state = Pbo()
    (tmp_path / "data").mkdir()
    unit = tmp_path / "pbo-update.path"
    unit.touch()
    state.unit = unit
    monkeypatch.setattr(app_updates, "UPDATE_DIR", tmp_path / "root")
    monkeypatch.setattr(app_updates, "PROC", tmp_path / "proc")
    monkeypatch.setattr(app_updates, "PATH_UNIT", unit)
    monkeypatch.setattr(app_updates, "_gone_since", None)
    monkeypatch.setattr(app_updates, "get_settings", lambda: state.settings)
    monkeypatch.setattr("app.services.disk_photos.get_settings", lambda: state.settings)
    monkeypatch.setattr(about, "installed_version", lambda: state.installed)
    monkeypatch.setattr(about, "latest_release", lambda refresh=False: state.latest)
    notification_engine.set_session_factory(session_factory)
    yield state
    notification_engine.set_session_factory(None)


def add_run(db, status=BackupRunStatus.RUNNING, **values):
    now = datetime.utcnow()
    run = ExternalBackupRun(disk_id=1, status=status, mode=ExternalBackupMode.DEDICATED, started_at=now, created_at=now, datastore_name="main", target_path="/x", auto_eject_after_success=True, **values)
    db.add(run)
    db.commit()
    return run


def add_disk(db):
    disk = ExternalDisk(id=1, serial_number="S1", display_name="Rotation A", capacity_gb=500, connected=True, presence_state="present", trusted=True, last_seen_at=datetime.utcnow())
    db.add(disk)
    db.commit()
    return disk


def code_of(error) -> str:
    return error.value.detail["code"]


# --- versions ------------------------------------------------------------------------------


def test_versions_follow_the_semver_order():
    ordered = ["v0.9.9", "v1.0.0-alpha", "v1.0.0-alpha.1", "v1.0.0-beta.2", "v1.0.0-beta.10", "v1.0.0-rc.1", "v1.0.0", "v1.0.1", "v1.10.0", "v2.0.0"]
    assert sorted(reversed(ordered), key=versions.parse) == ordered
    assert versions.compare("1.0.0", "v1.0.0") == 0
    for other in ("main@1a2b3c4", "local-2026", "dev", "", None, "v1.0", "v1.0.0;x", "v1.0.0-", "v٣.0.0"):
        assert versions.parse(other) is None and versions.compare(other, "v1.0.0") is None
    assert versions.is_major("v1.9.0", "v2.0.0-beta.1") and not versions.is_major("v1.0.0", "v1.9.0") and versions.is_major("main@1", "v1.0.0")


def test_each_channel_takes_its_own_releases():
    releases = [release("v1.2.0-beta.2", prerelease=True), release("v1.2.0-beta.10", prerelease=True), release("v1.1.0"), release("v9.0.0", draft=True), release("nightly"), "x"]
    assert versions.pick(releases, "stable")["tag_name"] == "v1.1.0"
    assert versions.pick(releases, "beta")["tag_name"] == "v1.2.0-beta.10"
    assert versions.pick([*releases, release("v1.2.0")], "beta")["tag_name"] == "v1.2.0"
    # A preview published as a normal release by mistake stays out of `stable`.
    assert versions.pick([release("v1.2.0-beta.1")], "stable") is None
    assert versions.pick({"message": "rate limited"}, "stable") is None


def test_update_runs_the_same_code_alone():
    command = [sys.executable, "-I", versions.__file__]
    listed = json.dumps([release("v1.0.0"), release("v1.1.0-beta.1", prerelease=True)])
    assert subprocess.run([*command, "pick", "beta"], input=listed, capture_output=True, text=True, check=True).stdout.strip() == "v1.1.0-beta.1"
    assert subprocess.run([*command, "compare", "v1.0.0-beta.2", "v1.0.0-beta.10"], capture_output=True, text=True, check=True).stdout.strip() == "-1"


@pytest.mark.parametrize(
    ("installed", "ref"),
    [("v1.0.0-beta.1", "v1.0.0-beta.1"), ("v1.2.0", "v1.2.0"), ("main@1a2b3c4", "main"), ("local-20261226120000", "main"), ("dev", "main")],
)
def test_the_documentation_is_the_one_of_the_installed_version(installed, ref):
    assert about.links(installed)["docs"] == f"https://github.com/{about.REPOSITORY}/tree/{ref}/docs"


def test_notes_are_plain_text():
    notes, cut = about.plain_notes('## News\r\n<img src="https://evil/x.png"><script>alert(1)</script>\n![shot](https://evil/y.png) see [docs](https://x) <!-- hidden\n --> 1 < 2')
    assert "<img" not in notes and "script>" not in notes and "https://" not in notes and "hidden" not in notes
    assert notes.startswith("## News") and "see docs" in notes and "1 < 2" in notes and cut is False
    long, cut = about.plain_notes("line\n" * 5000)
    assert cut and len(long) <= about.NOTES_LIMIT


def test_root_configuration_is_followed_and_checked(tmp_path, monkeypatch):
    conf = tmp_path / "update.conf"
    monkeypatch.setattr(about, "UPDATE_CONF", conf)
    assert about.releases_url() == f"https://api.github.com/repos/{about.REPOSITORY}/releases?per_page=50"
    conf.write_text("# REPO=a/b\nREPO=me/fork\n", encoding="utf-8")
    assert about.releases_url() == "https://api.github.com/repos/me/fork/releases?per_page=50"
    conf.write_text("RELEASES_URL=http://10.0.0.1:8099/x/\n", encoding="utf-8")
    assert about.releases_url() == "http://10.0.0.1:8099/x/releases"
    conf.write_text("REPO=../../x\nRELEASES_URL=file:///etc/passwd\n", encoding="utf-8")
    assert about.REPOSITORY in about.releases_url()


# --- the gate -----------------------------------------------------------------------------------


def test_request_closes_the_gate_and_drops_an_empty_file(db, pbo):
    row = app_updates.request(db, trigger="manual", username="admin")
    assert row.status == "requested" and row.notes == "News"
    assert pbo.request_file.read_bytes() == b""  # a signal, nothing to read
    with pytest.raises(HTTPException) as error:
        app_updates.request(db, trigger="manual")
    assert code_of(error) == "update_in_progress"


def test_nothing_new_starts_while_the_gate_is_closed(db, pbo):
    from app.services.backup_readiness import local_disk_reasons
    from app.services.direct_disks import _asked
    from app.services.disk_eject import _eject_from_host

    disk = add_disk(db)
    app_updates.request(db, trigger="manual")
    for start in (
        lambda: run_external_backup(db, 1, confirmation=True),
        lambda: _eject_from_host(db, disk),
        lambda: _asked(db, disk, "prepare").__enter__(),
    ):
        with pytest.raises(HTTPException) as error:
            start()
        assert error.value.status_code == 409 and code_of(error) == "update_in_progress"
        db.rollback()
    assert db.scalar(select(ExternalBackupRun)) is None
    assert "update_in_progress" in [reason["code"] for reason in local_disk_reasons(db, disk)]


def test_every_way_to_record_a_run_checks_the_gate():
    """A new place that creates a run must close the same door."""
    services = Path(app_updates.__file__).parent
    for name, expected in (("external_backups.py", 1), ("disk_eject.py", 2)):
        source = (services / name).read_text(encoding="utf-8")
        assert source.count("update_gate.assert_open(db)\n        db.add(run)") + source.count("update_gate.assert_open(db)\n    run = _create_eject_activity") == expected
    creators = [path.name for path in services.rglob("*.py") if "ExternalBackupRun(\n" in path.read_text(encoding="utf-8")]
    assert sorted(creators) == ["disk_eject.py", "external_backups.py"]


def test_waits_for_the_end_then_starts_and_survives_a_restart(db, pbo):
    add_disk(db)
    run = add_run(db)
    with pytest.raises(HTTPException) as error:
        app_updates.request(db, trigger="manual")
    assert code_of(error) == "update_busy" and error.value.detail["operations"] == [{"kind": "backup", "run_id": run.id, "disk_id": 1, "disk": "Rotation A"}]
    db.rollback()

    row = app_updates.request(db, trigger="manual", when_idle=True)
    assert row.status == "waiting" and not pbo.request_file.exists()
    app_updates.tick(db)  # nothing in memory: the row alone carries it
    assert row.status == "waiting"
    run.status = BackupRunStatus.SUCCESS
    db.commit()
    app_updates.tick(db)
    assert row.status == "requested" and pbo.request_file.exists()
    with pytest.raises(HTTPException) as error:
        app_updates.cancel(db)
    assert code_of(error) == "update_started"


def test_a_thread_still_tidying_up_counts_as_running(db, pbo):
    from app.services import run_control

    with run_control.bound(12):
        assert app_updates.request(db, trigger="manual", when_idle=True).status == "waiting"
    app_updates.tick(db)
    assert update_gate.current(db).status == "requested"


def test_cancel_opens_the_gate(db, pbo):
    add_disk(db)
    add_run(db)
    app_updates.request(db, trigger="manual", when_idle=True)
    assert app_updates.cancel(db).status == "cancelled"
    update_gate.assert_open(db)
    assert db.scalar(select(InboxItem)) is None  # the operator's choice, no alert
    with pytest.raises(HTTPException) as error:
        app_updates.cancel(db)
    assert code_of(error) == "update_none"


def test_work_on_a_direct_disk_counts(db, pbo):
    disk = add_disk(db)
    disk.direct = DirectDisk(mounted=False, volume_missing=False, storage_enabled=False, operation={"kind": "prepare", "status": "running"})
    db.commit()
    assert update_gate.operations(db) == [{"kind": "prepare", "run_id": None, "disk_id": 1, "disk": "Rotation A"}]
    disk.direct.operation = {"kind": "prepare", "status": "done"}
    db.commit()
    assert update_gate.operations(db) == []


@pytest.mark.parametrize("change, code", [
    (lambda pbo: pbo.unit.unlink(), "update_not_ready"),
    (lambda pbo: setattr(pbo, "latest", None), "update_unknown"),
    (lambda pbo: setattr(pbo, "installed", "v1.1.0"), "update_nothing"),
    (lambda pbo: setattr(pbo, "installed", "main@1a2b3c4"), "update_nothing"),
])  # fmt: skip
def test_refusals_leave_nothing(db, pbo, change, code):
    change(pbo)
    with pytest.raises(HTTPException) as error:
        app_updates.request(db, trigger="manual")
    assert code_of(error) == code
    assert update_gate.current(db) is None and not pbo.request_file.exists()


# --- what root answers -----------------------------------------------------------------------------


@pytest.mark.parametrize("answer, status, code, event", [
    ({"state": "success"}, "success", None, "app_updated"),
    ({"state": "failed", "code": "checksum_missing"}, "failed", "checksum_missing", "app_update_failed"),
    ({"state": "rolled_back", "code": "not_healthy", "message": "no answer"}, "rolled_back", "not_healthy", "app_update_failed"),
    ({"state": "up_to_date"}, "failed", "update_nothing", "app_update_failed"),
])  # fmt: skip
def test_the_result_of_root_ends_the_update(db, pbo, answer, status, code, event):
    row = app_updates.request(db, trigger="manual")
    pbo.root_says("running")
    app_updates.tick(db)
    assert row.status == "running" and app_updates.overview(db)["step"] == "python"
    pbo.root_says(**answer)
    app_updates.tick(db)
    assert (row.status, row.code) == (status, code)
    update_gate.assert_open(db)
    assert db.scalar(select(InboxItem.event)) == event
    assert db.scalar(select(ActivityEvent.action)) == f"app_update_{status}"
    last = app_updates.overview(db)["last"]
    assert last["seen"] is False
    app_updates.mark_seen(db)
    assert app_updates.overview(db)["last"]["seen"] is True


def test_an_old_result_is_not_the_answer(db, pbo):
    pbo.root_says("success", started=datetime.utcnow() - timedelta(minutes=5))
    row = app_updates.request(db, trigger="manual")
    app_updates.tick(db)
    assert row.status == "requested"


def test_root_never_starts(db, pbo):
    row = app_updates.request(db, trigger="manual")
    app_updates.tick(db, datetime.utcnow() + timedelta(seconds=100))
    assert row.status == "requested"
    app_updates.tick(db, datetime.utcnow() + timedelta(seconds=130))
    assert (row.status, row.code) == ("failed", "update_not_started")
    assert not pbo.request_file.exists()  # not started later, behind the operator's back
    update_gate.assert_open(db)


def test_update_disappeared_without_a_result(db, pbo, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(app_updates.time, "monotonic", lambda: clock[0])
    row = app_updates.request(db, trigger="manual")
    pbo.root_says("running", alive=False)  # another process has its number now
    app_updates.tick(db)
    clock[0] += 60
    app_updates.tick(db)
    assert row.status == "running"  # the recovery unit may be taking over
    pbo.root_says("running")
    app_updates.tick(db)
    pbo.root_says("running", alive=False)
    clock[0] += 60
    app_updates.tick(db)
    assert row.status == "running"  # counted again from the start
    clock[0] += 91
    app_updates.tick(db)
    assert (row.status, row.code) == ("failed", "update_interrupted")


def test_update_that_only_missed_its_last_lines(db, pbo, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(app_updates.time, "monotonic", lambda: clock[0])
    row = app_updates.request(db, trigger="manual")
    pbo.root_says("running", alive=False)
    pbo.installed = "v1.1.0"
    app_updates.tick(db)
    clock[0] += 91
    app_updates.tick(db)
    assert row.status == "success"


def test_power_cut_after_the_success_was_not_read(db, pbo):
    """Recovered, then `update` by hand answers "already up to date"."""
    row = app_updates.request(db, trigger="manual")
    pbo.root_says("running")
    app_updates.tick(db)
    pbo.installed = "v1.1.0"
    pbo.root_says("up_to_date")
    app_updates.tick(db)
    assert row.status == "success"


# --- `update` by hand ---------------------------------------------------------------------------------


@pytest.fixture
def cli(session_factory, monkeypatch):
    from app import update_cli

    monkeypatch.setattr("app.db.session.SessionLocal", session_factory)
    return update_cli.main


def test_cli_refuses_then_closes(db, pbo, cli, capsys):
    add_disk(db)
    run = add_run(db, restore=True)
    assert cli(["check"]) == cli(["close", "v1.0.0", "v1.1.0"]) == 3
    assert f"Running: restore (run {run.id}), disk Rotation A." in capsys.readouterr().out
    assert update_gate.current(db) is None
    run.status = BackupRunStatus.SUCCESS
    db.commit()
    assert cli(["check"]) == 0 and update_gate.current(db) is None
    assert cli(["close", "v1.0.0", "v1.1.0"]) == 0
    row = update_gate.current(db)
    assert (row.trigger, row.status, row.from_version, row.to_version) == ("command", "running", "v1.0.0", "v1.1.0")
    assert cli(["close"]) == cli([]) == cli(["open"]) == 2


def test_cli_takes_over_the_row_of_the_ui(db, pbo, cli):
    row = app_updates.request(db, trigger="manual", username="admin")
    assert cli(["close", "v1.0.0", "v1.1.1"]) == 0
    db.refresh(row)
    assert (row.trigger, row.status, row.to_version) == ("manual", "running", "v1.1.1")
    assert len(list(db.scalars(select(AppUpdate)))) == 1


@pytest.mark.skipif(not os.getenv("PBO_TEST_POSTGRES_URL"), reason="needs PBO_TEST_POSTGRES_URL")
def test_no_window_between_the_check_and_the_gate():
    """A backup being recorded and `update` closing the gate, on real sessions:
    one of them always sees the other."""
    server, name = make_url(os.environ["PBO_TEST_POSTGRES_URL"]), f"pbo_gate_{os.getpid()}"
    admin = create_engine(server, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f"CREATE DATABASE {name}"))
    engine = create_engine(server.set(database=name))
    try:
        _check_the_gate(engine)
    finally:
        engine.dispose()
        with admin.connect() as connection:
            connection.execute(text(f"DROP DATABASE {name} WITH (FORCE)"))
        admin.dispose()


def _check_the_gate(engine):
    from app.db.base import Base

    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, class_=Session)
    with factory() as db:
        add_disk(db)
    recorded, refused = threading.Event(), []

    def close():
        recorded.wait(5)
        with factory() as db:
            update_gate.hold(db)
            refused.extend(update_gate.operations(db))

    thread = threading.Thread(target=close)
    thread.start()
    with factory() as db:
        update_gate.assert_open(db)
        add = ExternalBackupRun(disk_id=1, status=BackupRunStatus.PENDING, mode=ExternalBackupMode.DEDICATED, started_at=datetime.utcnow(), created_at=datetime.utcnow(), datastore_name="m", target_path="/x")
        db.add(add)
        db.flush()
        recorded.set()
        thread.join(0.5)
        assert thread.is_alive()  # it waits for this transaction
        db.commit()
    thread.join(5)
    assert len(refused) == 1


# --- plannings ----------------------------------------------------------------------------------------


def planned(db, start, minutes=30, **values):
    event = ScheduledBackupEvent(
        title="Night", disk_serial="S1", datastore="main", window_starts_at=start, window_duration_minutes=minutes, recurrence_type=ScheduledBackupRecurrenceType.ONCE, enabled=True,
        timezone="UTC", created_at=start - timedelta(days=1), updated_at=start - timedelta(days=1), start_mode=ScheduledBackupStartMode.AUTO_ON_DISK_DETECTED, **values,
    )  # fmt: skip
    db.add(event)
    db.commit()
    return event


def test_a_backup_due_during_an_update_starts_after_it(db, pbo, monkeypatch):
    add_disk(db)
    start = datetime(2026, 12, 26, 21, 0)
    planned(db, start)
    started = []
    monkeypatch.setattr(planning_scheduler, "execute_external_backup_run", lambda run_id: None)

    def launch(session, disk_id, on_created, **_):
        update_gate.assert_open(session)
        run = add_run(session)
        on_created(run)
        started.append(disk_id)
        return run

    monkeypatch.setattr(planning_scheduler, "run_external_backup", launch)
    row = AppUpdate(trigger="manual", status="running", from_version="v1.0.0", to_version="v1.1.0", created_at=start - timedelta(minutes=5))
    db.add(row)
    db.commit()

    def turn(minutes):
        now = start + timedelta(minutes=minutes)
        planning_scheduler.create_due_runs(db, now)
        planning_scheduler.process_runs(db, now)
        return db.scalar(select(ScheduledBackupRun).where(ScheduledBackupRun.scheduled_for == start))

    assert turn(1).status == ScheduledBackupRunStatus.PENDING
    assert turn(90).status == ScheduledBackupRunStatus.PENDING  # its window is long over
    row.status, row.finished_at = "success", start + timedelta(minutes=95)
    db.commit()
    assert turn(96).status == ScheduledBackupRunStatus.RUNNING and started == [1]


def test_the_window_only_grows_by_the_time_lost(db, pbo):
    start, end = datetime(2026, 12, 26, 21, 0), datetime(2026, 12, 26, 21, 30)
    late = start + timedelta(hours=5)

    def update(first, last):
        db.add(AppUpdate(trigger="auto", status="success", from_version="a", created_at=start + timedelta(minutes=first), finished_at=start + timedelta(minutes=last)))
        db.commit()

    assert update_gate.extended_deadline(db, start, end, late) == end
    update(-60, -10)
    update(200, 210)
    assert update_gate.extended_deadline(db, start, end, late) == end
    update(-5, 10)  # ten minutes of the window
    assert update_gate.extended_deadline(db, start, end, late) == end + timedelta(minutes=10)
    update(35, 45)  # inside the extension
    assert update_gate.extended_deadline(db, start, end, late) == end + timedelta(minutes=20)


# --- automatic updates -----------------------------------------------------------------------------------

SATURDAY_4 = datetime(2026, 12, 26, 3, 10)  # 04:10 in Paris


@pytest.fixture
def auto(pbo):
    pbo.settings = Settings(data_dir=pbo.settings.data_dir, auto_update_app=True, auto_update_day="sat", auto_update_time="04:00", timezone="Europe/Paris")
    return pbo


def test_auto_is_off_by_default(db, pbo):
    assert Settings().auto_update_app is False
    assert app_updates.auto(db, SATURDAY_4) is None and update_gate.current(db) is None


def test_auto_installs_once_at_its_time(db, auto):
    for moment in (SATURDAY_4 - timedelta(minutes=11), SATURDAY_4 + timedelta(hours=1), SATURDAY_4 + timedelta(days=1)):
        app_updates.auto(db, moment)
        assert update_gate.current(db) is None
    app_updates.auto(db, SATURDAY_4)
    row = update_gate.current(db)
    assert (row.trigger, row.status) == ("auto", "requested")
    assert app_updates.overview(db)["auto"]["last"] == {"at": "2026-12-26T03:10:00Z", "version": "v1.1.0", "result": "started"}


def test_auto_slot_across_midnight(db, auto):
    auto.settings = Settings(data_dir=auto.settings.data_dir, auto_update_app=True, auto_update_day="fri", auto_update_time="23:30", timezone="Europe/Paris")
    app_updates.auto(db, datetime(2026, 12, 25, 23, 10))  # 00:10 on Saturday
    assert update_gate.current(db) is not None


@pytest.mark.parametrize("prepare, reason", [
    (lambda db, pbo: setattr(pbo, "latest", {**pbo.latest, "version": "v2.0.0"}), "auto_major"),
    (lambda db, pbo: setattr(pbo, "installed", "v1.1.0"), "update_nothing"),
    (lambda db, pbo: (add_disk(db), add_run(db)), "update_busy"),
    (lambda db, pbo: planned(db, SATURDAY_4 + timedelta(minutes=110)), "auto_planned_soon"),
    (lambda db, pbo: (db.add(AppUpdate(trigger="manual", status="rolled_back", from_version="v1.0.0", to_version="v1.1.0", finished_at=SATURDAY_4)), db.commit()), "auto_failed_before"),
])  # fmt: skip
def test_auto_waits_for_the_next_slot(db, auto, prepare, reason):
    prepare(db, auto)
    assert app_updates.auto(db, SATURDAY_4) == reason
    assert update_gate.current(db) is None and not auto.request_file.exists()
    assert app_updates.overview(db)["auto"]["last"]["result"] == reason
    assert app_updates.auto(db, SATURDAY_4 + timedelta(minutes=1)) is None  # not again before the next slot


def test_auto_accepts_a_planning_later_than_two_hours(db, auto):
    planned(db, SATURDAY_4 + timedelta(minutes=130))
    app_updates.auto(db, SATURDAY_4)
    assert update_gate.current(db) is not None


def test_a_new_version_is_announced_once_and_can_be_ignored(db, pbo):
    app_updates.announce(db)
    app_updates.announce(db)
    item = db.scalar(select(InboxItem))
    assert item.event == "app_update_available" and item.count == 1 and item.link == "/settings#about"
    app_updates.ignore(db, "v1.1.0")
    app_updates.announce(db)
    assert db.scalar(select(InboxItem)) is None and app_updates.overview(db)["ignored"] is True
    pbo.latest = {**pbo.latest, "version": "v1.2.0"}
    app_updates.announce(db)
    assert db.scalar(select(InboxItem)).params == {"version": "v1.2.0"} and app_updates.overview(db)["ignored"] is False


# --- HTTP -------------------------------------------------------------------------------------------------


def test_routes_need_a_session_and_follow_an_update(client, db, pbo, tmp_path):
    assert client.post("/api/v1/system/updates", json={}).status_code == 401
    assert client.get("/api/v1/system/updates/log").status_code == 401
    client.post("/api/v1/setup/admin", json=ADMIN)
    seen = client.get("/api/v1/system/updates").json()
    assert seen["update_available"] is True and seen["available"]["version"] == "v1.1.0" and seen["major"] is False and seen["current"] is None
    answer = client.post("/api/v1/system/updates", json={"when_idle": False, "version": "v0.1.0", "url": "https://evil"})
    assert answer.status_code == 202 and answer.json()["current"]["requested_by"] == "admin"
    assert client.post("/api/v1/system/updates", json={}).json()["detail"]["code"] == "update_in_progress"
    assert client.post("/api/v1/system/updates/cancel").json()["detail"]["code"] == "update_started"
    pbo.root_says("rolled_back", code="migrate_failed", message="boom")
    (tmp_path / "root" / "update.log").write_bytes(b"\x1b[1;34m==>\x1b[0m Stopping\n")
    app_updates.tick(db)
    assert client.get("/api/v1/system/updates/log").text == "==> Stopping\n"
    items = client.get("/api/v1/activity-events/feed?days=1").json()
    entry = next(item for item in (items["items"] if isinstance(items, dict) else items) if item["type"] == "update")
    assert (entry["status"], entry["to_version"], entry["step"]) == ("rolled_back", "v1.1.0", "migrate_failed")
    assert client.post("/api/v1/system/updates/seen").json()["last"]["seen"] is True


def test_settings_of_the_updates_are_checked(client):
    client.post("/api/v1/setup/admin", json=ADMIN)
    for values in ({"UPDATE_CHANNEL": "nightly"}, {"AUTO_UPDATE_TIME": "25:00"}, {"AUTO_UPDATE_TIME": "4:00"}, {"AUTO_UPDATE_DAY": "monday"}):
        assert client.patch("/api/v1/settings", json={"values": values}).status_code == 422
    assert client.patch("/api/v1/settings", json={"values": {"UPDATE_CHANNEL": "beta", "AUTO_UPDATE_TIME": "23:30", "AUTO_UPDATE_DAY": "sun", "AUTO_UPDATE_APP": True}}).status_code == 200


def test_a_new_install_starts_on_the_channel_of_its_installer(db):
    """`pbo-install.sh --channel beta` writes PBO_CHANNEL; it is read once."""
    from app.models import AppSetting
    from app.services import settings_service

    def channel(value):
        settings_service.ensure_update_channel(db, {"PBO_CHANNEL": value} if value else {})
        return settings_service.effective_settings(db).update_channel

    for value in ("", "stable", "nightly", "beta; rm"):
        assert channel(value) == "stable" and db.get(AppSetting, "UPDATE_CHANNEL") is None
    assert channel("beta") == "beta" == db.get(AppSetting, "UPDATE_CHANNEL").value  # what `update` reads
    settings_service.update_settings(db, {"UPDATE_CHANNEL": "stable"})
    assert channel("beta") == "stable"  # the operator changed it: the next starts keep it


def test_an_install_in_use_never_takes_the_channel_of_the_environment(db):
    from datetime import datetime, timezone

    from app.models import AppSetting
    from app.services import settings_service, setup_wizard

    setup_wizard.save_progress(db, step="done")
    db.get(setup_wizard.SetupProgress, 1).completed_at = datetime.now(timezone.utc)
    db.commit()
    settings_service.ensure_update_channel(db, {"PBO_CHANNEL": "beta"})
    assert db.get(AppSetting, "UPDATE_CHANNEL") is None
