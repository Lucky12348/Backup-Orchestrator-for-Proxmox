"""Phase 8.2: the engine of each backup mode. The interface is complete, the
common code calls it in the right order (the full traces are in
test_run_traces.py), and the "direct" mode refuses what it cannot do yet, and
what belongs to PBS, without a single call to an agent nor to PBS. What it does
is in test_direct_mode.py."""

import asyncio
import inspect
from contextlib import ExitStack
from dataclasses import replace
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
from pbs_fake import FakePBS
from test_disk_guards import _disk, _flow, _run, _source
from test_disk_states import ADMIN

from app.core.config import BACKUP_MODE_DIRECT, Settings
from app.models import BackupRunStatus, ExternalBackupRun, ExternalDisk
from app.models.app_setting import AppSetting
from app.models.scheduled_backup import (
    ScheduledBackupEvent,
    ScheduledBackupRecurrenceType,
    ScheduledBackupRun,
    ScheduledBackupRunStatus,
    ScheduledBackupStartMode,
)
from app.services import engines, run_control, settings_service
from app.services.engines.base import BackupEngine
from app.services.engines.pbs import PbsEngine
from app.services.external_backups import append_external_backup_run_log, execute_external_backup_run

CODE = "backup_mode_not_available"
OPERATIONS = sorted(BackupEngine.__abstractmethods__)


# --- the interface ----------------------------------------------------------------------------
def test_pbs_engine_implements_the_whole_interface_and_nothing_else():
    assert isinstance(engines.get_engine(), PbsEngine)
    assert PbsEngine.__abstractmethods__ == frozenset()
    assert sorted(name for name in vars(PbsEngine) if not name.startswith("_")) == OPERATIONS
    for name in OPERATIONS:
        ours, declared = inspect.signature(getattr(PbsEngine, name)), inspect.signature(getattr(BackupEngine, name))
        assert list(ours.parameters) == list(declared.parameters), name


def test_every_operation_of_the_interface_is_used_by_the_common_code():
    from pathlib import Path

    app = Path(engines.__file__).parents[2]
    common = "\n".join(path.read_text(encoding="utf-8") for path in app.rglob("*.py") if path.parent.name != "engines")
    assert [name for name in OPERATIONS if f"engine.{name}(" not in common and f"get_engine().{name}(" not in common] == []


def _calls(db, session_factory, cancel_on: str | None = None, **run_values) -> tuple[list[str], ExternalBackupRun]:
    """Engine operations of the second run of a disk, in order."""
    calls: list[str] = []
    fake = FakePBS()
    _source(fake)
    disk = _disk(db)
    with ExitStack() as stack:
        _flow(stack, fake, session_factory)
        stack.enter_context(patch("app.services.disk_eject._detach_usb_passthrough_from_pbs_vm", lambda disk: "detached"))
        stack.enter_context(patch("app.services.disk_eject._attempt_disk_spin_down", lambda disk: None))
        execute_external_backup_run(_run(db, disk).id)
        db.expire_all()
        run = _run(db, db.get(ExternalDisk, disk.id), **run_values)

        def spy(name):
            original = getattr(PbsEngine, name)

            def wrapper(self, *args, **kwargs):
                calls.append(name)
                if name == cancel_on:
                    run_control.request(run.id)
                return original(self, *args, **kwargs)

            return wrapper

        for name in OPERATIONS:
            if name != "watch":
                stack.enter_context(patch.object(PbsEngine, name, spy(name)))
        execute_external_backup_run(run.id)
    db.expire_all()
    return calls, db.get(ExternalBackupRun, run.id)


BACKUP = ["open_run", "make_available", "prepare_and_copy", "cleanup", "refresh_contents"]


def test_steps_of_a_backup(db, session_factory):
    calls, run = _calls(db, session_factory)
    assert calls == [*BACKUP, "end_run"] and run.status == BackupRunStatus.SUCCESS


def test_steps_of_a_backup_verified_then_ejected(db, session_factory):
    calls, run = _calls(db, session_factory, verify_after_backup=True, auto_eject_after_success=True)
    assert calls == [*BACKUP, "verify_copied", "eject_within_run", "end_run"] and run.current_step == "ejected"


def test_steps_of_a_verification(db, session_factory):
    calls, run = _calls(db, session_factory, verify_only=True, verify_after_backup=True)
    assert calls == ["open_run", "make_available", "verify_disk", "release", "end_run"] and run.current_step == "released"


def test_steps_of_a_verification_that_ejects(db, session_factory):
    calls, _ = _calls(db, session_factory, verify_only=True, verify_after_backup=True, auto_eject_after_success=True)
    assert calls == ["open_run", "make_available", "verify_disk", "eject_within_run", "end_run"]


@pytest.mark.parametrize("step", ["make_available", "prepare_and_copy", "cleanup", "refresh_contents"])
def test_a_cancelled_run_stops_at_the_next_checkpoint_and_gives_the_disk_back(db, session_factory, step):
    calls, run = _calls(db, session_factory, cancel_on=step, verify_after_backup=True, auto_eject_after_success=True)
    assert calls == [*BACKUP[: BACKUP.index(step) + 1], "release_cancelled", "end_run"]
    assert (run.status, run.current_step) == (BackupRunStatus.FAILED, "cancelled")


def test_partial_sync_failure_keeps_its_readable_message(db):
    run = _run(db, _disk(db))
    append_external_backup_run_log(db, run.id, step="sync_job", message="sync failed with some errors.", stream="stderr")
    db.refresh(run)
    assert run.progress_message and run.progress_message != "sync failed with some errors."


# --- the setting -------------------------------------------------------------------------------
def test_every_install_is_stored_as_pbs_and_never_moved(db):
    assert settings_service.ensure_backup_mode(db) == "pbs"
    assert db.get(AppSetting, "BACKUP_MODE").value == "pbs"
    db.get(AppSetting, "BACKUP_MODE").value = BACKUP_MODE_DIRECT  # what a later installer will write
    db.commit()
    assert settings_service.ensure_backup_mode(db) == BACKUP_MODE_DIRECT
    assert settings_service.effective_settings(db).backup_mode == BACKUP_MODE_DIRECT


def test_the_environment_cannot_choose_the_mode(db, secret_key):
    assert "BACKUP_MODE" not in settings_service.import_settings_from_env(db, {"BACKUP_MODE": "direct", "TIMEZONE": "Europe/Paris"})
    assert db.get(AppSetting, "BACKUP_MODE") is None


@pytest.mark.parametrize("value", ["direct", "pbs", None])
def test_the_api_refuses_to_change_the_mode(client, session_factory, value):
    client.post("/api/v1/setup/admin", json=ADMIN)
    with session_factory() as db:
        settings_service.ensure_backup_mode(db)
    answer = client.patch("/api/v1/settings", json={"values": {"BACKUP_MODE": value, "ROTATION_STALE_DAYS": 12}})
    assert answer.status_code == 422 and "cannot be changed" in answer.json()["detail"]
    items = {item["key"]: item["value"] for item in client.get("/api/v1/settings").json()}
    assert items["BACKUP_MODE"] == "pbs" and items["ROTATION_STALE_DAYS"] == 30  # nothing of the request is saved


def test_the_mode_is_shown_in_system(client):
    client.post("/api/v1/setup/admin", json=ADMIN)
    with patch("app.services.about.latest_release", lambda refresh=False: None):
        assert client.get("/api/v1/system/about").json()["backup_mode"] == "pbs"
    version = client.get("/api/v1/system/version").json()
    assert version["backup_mode"] == "pbs" and version["pbs_mode"] == "agent"


# --- direct: refused, nothing touched ---------------------------------------------------------------
@pytest.fixture
def direct():
    """BACKUP_MODE=direct; every call to an agent, PBS or Proxmox is recorded."""
    calls: list[tuple] = []

    def record(self, *args, **kwargs):
        calls.append((type(self).__name__, *args))
        raise AssertionError(f"network call in direct mode: {args}")

    with ExitStack() as stack:
        settings = replace(Settings(), backup_mode=BACKUP_MODE_DIRECT, host_agent_base_url="https://host:8090", pbs_api_url="https://pbs:8007", pbs_mode="api")
        stack.enter_context(patch("app.services.engines.get_settings", lambda: settings))
        for target in ("host_agent.HostAgentClient", "pbs_client.PBSClient", "proxmox_client.ProxmoxClient"):
            stack.enter_context(patch(f"app.services.{target}._request", record))
        yield calls


ENTRY_POINTS = [
    ("post", "/external-backups/run", {"disk_id": 1, "confirmation": True}),
    ("get", "/external-backups/preview/1", None),
    ("post", "/external-backups/legacy-objects/cleanup", None),
    ("get", "/external-backups/temporary-objects/status", None),
    ("post", "/external-backups/temporary-objects/cleanup", None),
    ("post", "/disks/1/verify", {"confirmation": True}),
    ("post", "/disks/1/repair", {"confirmation": True}),
    ("post", "/disks/1/contents/refresh", None),
    ("post", "/disks/1/handoff-to-pbs", {"confirmation": True}),
    ("delete", "/disks/1/handoff-to-pbs", None),
    ("get", "/disks/1/pbs-visibility", None),
    ("post", "/planning/events/1/run-now", None),
    ("post", "/planning/runs/1/confirm", None),
    ("get", "/datastores", None),
    ("put", "/datastores/source", {"name": "main"}),
    ("post", "/integrations/pbs/sync", None),
]


@pytest.mark.parametrize(("method", "path", "body"), ENTRY_POINTS, ids=[f"{m} {p}" for m, p, _ in ENTRY_POINTS])
def test_direct_mode_refuses_every_entry_point(client, session_factory, direct, method, path, body):
    client.post("/api/v1/setup/admin", json=ADMIN)
    with session_factory() as db:
        _disk(db, prepared_as_pbs_datastore=True, pbs_datastore_name="pbo-wd-123")
        before = dict(db.get(ExternalDisk, 1).__dict__)
    answer = client.request(method, f"/api/v1{path}", json=body)
    assert (answer.status_code, answer.json()["detail"]["code"]) == (409, CODE)
    with session_factory() as db:
        after = dict(db.get(ExternalDisk, 1).__dict__)
        assert {k: v for k, v in after.items() if k[0] != "_"} == {k: v for k, v in before.items() if k[0] != "_"}
        assert db.query(ExternalBackupRun).count() == 0
    assert direct == []


def test_direct_mode_planned_backup_starts_nothing(db, direct):
    from app.services.planning_scheduler import process_runs

    disk = _disk(db, presence_state="present")
    now = datetime.utcnow()
    event = ScheduledBackupEvent(
        title="Rotation", enabled=True, disk_serial=disk.serial_number, datastore="main", timezone="Europe/Paris",
        recurrence_type=ScheduledBackupRecurrenceType.ONCE, recurrence_config={}, window_starts_at=now - timedelta(minutes=5),
        window_duration_minutes=60, notify_before_minutes=0, start_mode=ScheduledBackupStartMode.AUTO_ON_DISK_DETECTED,
        created_at=now, updated_at=now,
    )
    db.add(event)
    db.commit()
    db.add(ScheduledBackupRun(
        event_id=event.id, scheduled_for=event.window_starts_at, window_starts_at=event.window_starts_at,
        window_ends_at=now + timedelta(minutes=55), status=ScheduledBackupRunStatus.PENDING, disk_serial=disk.serial_number,
        created_at=now, updated_at=now,
    ))
    db.commit()
    process_runs(db, now)
    planned = db.query(ScheduledBackupRun).one()
    # Phase 8.3: closed silently, neither a failure nor a missed rotation.
    assert planned.status == ScheduledBackupRunStatus.CANCELLED and planned.error == CODE
    assert db.query(ExternalBackupRun).count() == 0 and direct == []


def test_direct_mode_ends_a_leftover_run_without_touching_the_disk(db, session_factory, direct):
    run = _run(db, _disk(db))
    with patch("app.services.external_backups.SessionLocal", session_factory):
        execute_external_backup_run(run.id)
    db.expire_all()
    stored, disk = db.get(ExternalBackupRun, run.id), db.get(ExternalDisk, run.disk_id)
    assert stored.status == BackupRunStatus.FAILED and stored.finished_at and "direct" in stored.message
    assert disk.pbs_handoff_slot == "usb0" and direct == []


def test_direct_mode_starts_no_pbs_watch(direct):
    from app import main
    from app.services import sync_state

    seen: list = []

    async def watch(session_factory):
        seen.append(session_factory)

    async def start():
        await main.start_engine_watch()

    # Phase 8.3: this mode watches its own disks, never the PBS passthrough.
    with patch("app.services.direct_disks.watch", watch), patch("app.services.passthrough_watch.watch", side_effect=AssertionError):
        asyncio.run(start())
    assert seen == [main.SessionLocal]
    started: list = []
    with patch.object(sync_state, "_start_if_stale", lambda lock, state, interval, target: started.append(target) or True):
        result = sync_state.trigger_auto_sync_if_stale(replace(Settings(), backup_mode=BACKUP_MODE_DIRECT))
        assert result["pbs_triggered"] is False and started == [sync_state.run_proxmox_sync_guarded]
        assert sync_state.trigger_auto_sync_if_stale(Settings())["pbs_triggered"] is True
    assert direct == []


def test_pbs_mode_starts_the_passthrough_watch():
    from app import main

    seen: list = []

    async def watch(session_factory):
        seen.append(session_factory)

    async def start():
        await main.start_engine_watch()

    with patch("app.services.passthrough_watch.watch", watch):
        asyncio.run(start())
    assert seen == [main.SessionLocal]
