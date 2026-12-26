"""Phase 8.4, BACKUP_MODE=direct: copying the machines onto the disk with vzdump.
Proxmox and the host agent are simulated at the network (test_direct_mode.py,
vzdump_fake.py)."""

import time
from datetime import datetime, timedelta
from unittest.mock import patch

import httpx
import pytest
from test_direct_mode import NAME, _eject_and_replug, _prepare, _read, host, web  # noqa: F401 - fixtures
from vzdump_fake import GIB, SECRET, Tasks

from app.models import ActivityEvent, DirectCopy, ExternalBackupRun, ExternalDisk, VirtualMachine
from app.models.virtual_machine import VMType
from app.services import direct_backup, direct_contents, direct_disks, guest_volumes, run_control, vzdump
from app.services.external_backups import execute_external_backup_run
from app.services.host_agent import HostAgentError
from app.services.run_log import run_journal

STORAGE = "pbo-wd123abcd"
DOWN = HostAgentError("down", stdout_log=None, stderr_log=None, command_summary=None, execution_cwd=None, return_code=None)


@pytest.fixture
def vzd(web, host, session_factory, monkeypatch):  # noqa: F811
    """A prepared disk and three machines: two VMs, one container."""
    host.pve.guests = {
        "qemu/100": {"name": SECRET, "scsi0": "local-lvm:vm-100-disk-0,size=8G", "scsi1": "tank:vm-100-disk-1,backup=0,size=500G", "ide2": "none,media=cdrom"},
        "lxc/101": {"rootfs": "local-lvm:vm-101-disk-0,size=4G", "mp0": "/tank/media,mp=/media", "mp1": "local-lvm:vm-101-disk-1,mp=/data,size=100G"},
        "qemu/102": {"scsi0": "local-lvm:vm-102-disk-0,size=2G"},
    }
    with session_factory() as db:
        for vmid, kind in ((100, VMType.VM), (101, VMType.CT), (102, VMType.VM)):
            db.add(VirtualMachine(name=f"machine-{vmid}", vm_type=kind, source="proxmox", external_id=str(vmid), node_name="pve1", size_gb=10, enabled=True))
        db.commit()
    for name, value in (("POLL_SECONDS", 0), ("DISK_CHECK_SECONDS", 0), ("AGENT_PATIENCE", 0.05), ("PROXMOX_PATIENCE", 0.05), ("STOP_PATIENCE", 0.5), ("LOCK_PATIENCE", 0)):
        monkeypatch.setattr(direct_backup, name, value)
    monkeypatch.setattr(direct_backup, "_spawn", lambda target, run_id: target(run_id))
    guest_volumes.reset_cache()
    _prepare(web)
    return Tasks(host)


def _start(web, **body):  # noqa: F811
    return web.post("/api/v1/external-backups/run", json={"disk_id": 1, "confirmation": True, **body})


def _get(web, run_id=1) -> dict:  # noqa: F811
    return web.get(f"/api/v1/external-backups/runs/{run_id}").json()


def _last(web, **body) -> dict:  # noqa: F811
    answer = _start(web, **body)
    assert answer.status_code == 200, answer.json()
    return _get(web, answer.json()["id"])


def _entries(session_factory) -> list[dict]:
    with session_factory() as db:
        run = db.query(ExternalBackupRun).order_by(ExternalBackupRun.id.desc()).first()
        return run_journal(run, db.get(ExternalDisk, run.disk_id))["entries"]


def _codes(session_factory) -> list[str]:
    """Every line of PBO has one: the UI translates them all."""
    codes = [entry["code"] for entry in _entries(session_factory) if entry["source"] == "pbo"]
    assert None not in codes, [entry["text"] for entry in _entries(session_factory) if entry["source"] == "pbo" and not entry["code"]]
    return codes


def _state(run) -> list[str]:
    return [f"{machine['group']} {machine['status']}" for machine in run["machines"]]


def _finished(host) -> set[str]:  # noqa: F811
    return {name.split("-")[2] for name in host.files if name.endswith(".zst")}


def _unfinished(host) -> list[str]:  # noqa: F811
    return [name for name in host.files if name.endswith(".dat")]


# --- a backup ------------------------------------------------------------------------------------
def test_every_machine_is_copied_one_after_the_other(web, host, vzd, session_factory):  # noqa: F811
    run = _last(web, verify_after_backup=True)
    assert run["status"] == "success" and _state(run) == ["vm/100 done", "ct/101 done", "vm/102 done"]
    assert {machine["verify_result"] for machine in run["machines"]} == {"ok"}
    assert (run["completed_groups"], run["total_groups"], run["progress_percent"], run["downloaded_bytes"]) == (3, 3, 100, 7 * GIB)
    assert run["target_path"] == "/mnt/pbo/wd123abcd" and run["source_datastore"] == "pve1" and run["kind"] == "backup"
    assert run["message"].startswith("Copied 3 of 3 machine(s): 7516192768 bytes in ") and run["verify_after_backup"]
    assert _finished(host) == {"100", "101", "102"} and host.mounted
    assert _codes(session_factory) == [
        "run_created", "verify_requested", "space_estimate_max", "run_starting", "direct_mounting", "direct_ready",
        "copy_start", "copy_excluded_no_backup", "copy_task_started", "copy_done",
        "copy_start", "copy_excluded_bind_mount", "copy_excluded_no_backup", "copy_task_started", "copy_done",
        "copy_start", "copy_task_started", "copy_done",
        "contents_updated", *["read_back_start", "read_back_ok"] * 3,
        "retention_applying", *["retention_kept_last"] * 3, "retention_result", "copy_summary",
    ]  # fmt: skip


def test_the_parameters_of_the_task(web, vzd):  # noqa: F811
    _last(web)
    assert vzd.seen[0] == {
        "vmid": "100", "storage": STORAGE, "mode": "snapshot", "compress": "zstd", "prune-backups": "keep-all=1",
        "notification-mode": "legacy-sendmail", "mailnotification": "failure",
    }  # fmt: skip
    for data in vzd.seen:  # never without: Proxmox would apply a retention and delete old backups
        assert data["prune-backups"] == "keep-all=1"
        assert not {"tmpdir", "dumpdir", "script", "job-id", "bwlimit", "ionice", "performance", "remove", "all"} & set(data)


def test_an_older_proxmox_without_notification_mode(web, host, vzd):  # noqa: F811
    def older(data):
        if "notification-mode" in data:
            raise RuntimeError("HTTP 400: Parameter verification failed. notification-mode: property is not defined in schema")
        return vzd.launch(data)

    host.pve.launch = older
    assert _last(web)["status"] == "success"
    assert len(vzd.seen) == 3 and all(data["prune-backups"] == "keep-all=1" for data in vzd.seen)


def test_the_selection_is_the_one_of_the_pbs_mode(web, vzd, session_factory):  # noqa: F811
    from app.services.asset_ignores import upsert_asset_ignore
    from app.services.external_backups import run_external_backup

    with session_factory() as db:
        upsert_asset_ignore(db, source="proxmox", node="pve1", vmid="102", ignored=True, reason="test")
        db.commit()
        run = run_external_backup(db, 1, True, group_filter=["group:ct/101"])
    execute_external_backup_run(run.id)
    assert [data["vmid"] for data in vzd.seen] == ["101"]
    assert _state(_last(web)) == ["vm/100 done", "ct/101 done"]


def test_the_vzdump_log_is_readable_and_holds_no_name(web, vzd, session_factory):  # noqa: F811
    run = _last(web)
    texts = [entry["text"] for entry in _entries(session_factory) if entry["source"] == "proxmox"]
    assert "Finished Backup of VM 100 (00:00:10)" in texts and not any("%" in text for text in texts)
    written = (run["stdout_log"] or "") + (run["stderr_log"] or "") + str(_read(web))
    assert SECRET not in written and "secret note" not in written


def test_a_vm_has_a_percentage_a_container_only_its_written_data(web, vzd, session_factory):  # noqa: F811
    seen = {}

    def look(guest):
        def action():
            with session_factory() as db:
                copy = db.query(DirectCopy).filter_by(guest=guest, status="running").one()
                run = db.get(ExternalBackupRun, copy.run_id)
                seen[guest] = (copy.percent, copy.speed, copy.written_bytes, run.current_group, run.progress_percent, run.completed_groups)

        return action

    vzd.at = {("vm/100", 3): look("vm/100"), ("ct/101", 2): lambda: time.sleep(0.05), ("ct/101", 3): look("ct/101")}
    _last(web)
    assert seen["vm/100"] == (50, "341.3 MiB/s", 2 * GIB, "vm/100", 16.7, 0)
    percent, speed, *rest = seen["ct/101"]
    assert percent is None and speed.endswith(" MiB/s") and rest == [GIB, "ct/101", 33.3, 1]


def test_another_proxmox_backup_holds_the_lock(web, vzd, session_factory):  # noqa: F811
    vzd.wait_for_lock = {"vm/100"}
    assert _last(web)["status"] == "success"
    codes = _codes(session_factory)
    assert codes.index("copy_task_started") < codes.index("copy_lock_wait") < codes.index("copy_lock_got") < codes.index("copy_done")


def test_the_lock_was_never_free(web, vzd, session_factory):  # noqa: F811
    vzd.wait_for_lock, vzd.plan = {"vm/100"}, {"vm/100": "timeout"}
    run = _last(web)
    assert run["machines"][0]["code"] == "lock_timeout" and _state(run)[1:] == ["ct/101 done", "vm/102 done"]
    assert "copy_failed_lock_timeout" in _codes(session_factory)


# --- failures ---------------------------------------------------------------------------------------
def test_one_machine_out_of_three_fails(web, host, vzd, session_factory):  # noqa: F811
    vzd.plan = {"ct/101": "fail"}
    run = _last(web)
    assert (run["status"], run["current_step"]) == ("failed", "copy_partial")
    assert _state(run) == ["vm/100 done", "ct/101 failed", "vm/102 done"]
    assert run["failed_groups"] == [{"group": "ct/101", "reason": "command 'tar' failed: exit code 2", "code": "copy_failed"}]
    assert _finished(host) == {"100", "102"} and not _unfinished(host)
    codes = _codes(session_factory)
    assert "copy_file_removed" in codes and codes[-1] == "copy_partial"
    # The machines copied are known even though the run failed.
    assert {item["group"] for item in web.get("/api/v1/disks/1/contents").json()["items"]} == {"vm/100", "vm/102"}


def test_every_machine_fails(web, vzd, session_factory):  # noqa: F811
    vzd.plan = {"vm/100": "fail", "ct/101": "fail", "vm/102": "fail"}
    assert _last(web)["current_step"] == "copy_failed" and _codes(session_factory)[-1] == "copy_none"


def test_the_disk_is_full_during_a_copy(web, host, vzd, session_factory):  # noqa: F811
    _last(web)
    before = dict(host.files)
    vzd.plan = {"ct/101": "full"}
    run = _last(web)
    assert run["current_step"] == "copy_disk_full" and _state(run) == ["vm/100 done", "ct/101 failed", "vm/102 skipped"]
    assert run["failed_groups"][0]["code"] == "disk_full"
    assert before.items() <= host.files.items() and not _unfinished(host)
    assert [data["vmid"] for data in vzd.seen[3:]] == ["100", "101"]
    assert _codes(session_factory)[-1] == "copy_disk_full"


def test_not_enough_room_before_a_machine(web, host, vzd, session_factory):  # noqa: F811
    _last(web)

    def shrinks():
        host.total = host.used + sum(host.files.values()) + 3 * GIB

    vzd.at = {("vm/100", 2): shrinks}
    before = dict(host.files)
    run = _last(web)
    assert run["current_step"] == "copy_disk_full" and _state(run) == ["vm/100 done", "ct/101 failed", "vm/102 skipped"]
    assert before.items() <= host.files.items() and "copy_no_space" in _codes(session_factory)


@pytest.mark.parametrize("plan", ["empty", "silent"])
def test_a_task_without_a_real_file_is_not_a_copy(web, vzd, session_factory, plan):  # noqa: F811
    vzd.plan = {"vm/102": plan}
    run = _last(web)
    assert run["current_step"] == "copy_partial" and run["machines"][2]["code"] == "no_file"
    assert "copy_failed_no_file" in _codes(session_factory)


def test_a_copy_with_warnings_counts(web, vzd):  # noqa: F811
    vzd.plan = {"vm/102": "warnings"}
    assert _last(web)["status"] == "success"


def test_proxmox_refuses_every_machine(web, vzd, session_factory):  # noqa: F811
    vzd.refuse = RuntimeError("HTTP 403: Permission check failed (/vms/100, VM.Backup)")
    run = _last(web)
    assert run["current_step"] == "copy_failed" and {item["code"] for item in run["failed_groups"]} == {"permission"}
    assert "pveum role modify PBO" in run["machines"][0]["reason"] and "copy_failed_permission" in _codes(session_factory)


def test_a_lock_left_on_a_machine_is_shown_not_removed(web, host, vzd, session_factory):  # noqa: F811
    vzd.plan = {"vm/100": "locked"}
    _last(web)
    _codes(session_factory)
    line = next(entry for entry in _entries(session_factory) if entry["code"] == "copy_guest_locked")
    assert line["params"] == {"guest": "vm/100", "command": "qm unlock 100"}
    assert host.pve.guests["qemu/100"]["lock"] == "backup"
    assert {path for _method, path, *_ in host.pve.calls} <= {"storage", f"storage/{STORAGE}", "nodes/pve1/vzdump"}


def test_the_storage_is_no_longer_active(web, host, vzd):  # noqa: F811
    vzd.at = {("vm/100", 3): lambda: setattr(host.pve, "storage_down", True)}
    run = _last(web)
    assert run["current_step"] == "copy_storage_unavailable" and _state(run) == ["vm/100 done", "ct/101 skipped", "vm/102 skipped"]


def test_a_disk_unmounted_by_someone_stops_the_run(web, host, vzd):  # noqa: F811
    # The database still says "mounted": only the host knows.
    vzd.at = {("vm/100", 2): lambda: setattr(host, "mounted", False)}
    run = _last(web)
    assert run["current_step"] == "copy_disk_unavailable" and len(vzd.seen) == 1
    assert next(iter(host.pve.tasks.values()))["status"] == "stopped"


# --- cancel --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("guest", ["vm/100", "ct/101"])
def test_cancel_during_a_copy(web, host, vzd, session_factory, guest):  # noqa: F811
    others = {"vzdump-qemu-900-2020_01_01-00_00_00.vma.dat": 5, "holiday.jpg": 7}
    host.files.update(others)

    def cancel():
        assert web.post("/api/v1/external-backups/runs/1/cancel").status_code == 202

    vzd.at = {(guest, 2): cancel}
    with patch("app.services.notifications.emit") as emitted:
        run = _last(web, auto_eject_after_success=True)
    assert (run["status"], run["current_step"]) == ("failed", "cancelled")
    states = dict(state.split() for state in _state(run))
    assert states[guest] == "cancelled" and states["vm/102"] == "skipped"
    stopped = [task for method, _kind, task in host.pve.calls if method == "DELETE"]
    assert len(stopped) == 1 and host.pve.tasks[stopped[0]]["status"] == "stopped"
    assert others.items() <= host.files.items() and _unfinished(host) == ["vzdump-qemu-900-2020_01_01-00_00_00.vma.dat"]
    assert _finished(host) == ({"100"} if guest == "ct/101" else set())
    assert host.mounted and _read(web)["direct_disk"]["state"] == "mounted"  # ready, not ejected
    codes = _codes(session_factory)
    assert "copy_file_removed" in codes and codes[-2:] == ["direct_kept_mounted", "run_cancelled"]
    assert [call.args[0] for call in emitted.call_args_list] == ["run_interrupted"] and emitted.call_args.kwargs["level"] == "info"
    assert "still mounted" in str(emitted.call_args.kwargs["params"]["detail"])


def test_a_copy_that_ends_while_it_is_cancelled_is_kept(web, host, vzd, session_factory):  # noqa: F811
    stop = host.pve.request

    def too_late(method, path, *, data=None):
        if method == "DELETE":
            while next(iter(host.pve.tasks.values()))["status"] == "running":
                vzd.advance(next(iter(host.pve.tasks.values())))
            return None
        return stop(method, path, data=data)

    host.pve.request = too_late
    vzd.at = {("vm/100", 2): lambda: run_control.request(1)}
    run = _last(web)
    assert run["current_step"] == "cancelled" and _state(run) == ["vm/100 done", "ct/101 skipped", "vm/102 skipped"]
    assert _finished(host) == {"100"} and web.get("/api/v1/disks/1/contents").json()["items"][0]["foreign"] == 0


def test_nothing_is_cleaned_while_the_task_may_still_run(web, host, vzd, session_factory):  # noqa: F811
    stubborn = {"on": True}

    def ignores_the_stop(task):
        if not (task.get("stop") and stubborn["on"]):
            vzd.advance(task)

    host.pve.advance = ignores_the_stop
    vzd.at = {("vm/100", 2): lambda: run_control.request(1)}
    assert _last(web)["current_step"] == "cancelled" and "copy_file_kept" in _codes(session_factory)
    assert "clean-dump" not in host.kinds() and _unfinished(host)
    stubborn["on"] = False
    with session_factory() as db:
        direct_disks.reconcile(db)  # the watch, later
    assert not _unfinished(host)


# --- the disk is pulled out ---------------------------------------------------------------------------------
def test_the_disk_is_pulled_out_during_a_copy(web, host, vzd, session_factory):  # noqa: F811
    kept: dict = {}

    def pull():
        kept.update(host.files)
        host.files.clear()
        host.present, host.mounted, host.dead = False, False, True

    vzd.at = {("vm/100", 2): pull}
    with patch("app.services.notifications.emit") as emitted:
        run = _last(web, auto_eject_after_success=True)
    assert (run["status"], run["current_step"], run["interrupted"]) == ("failed", "disk_pulled", "during_copy")
    assert _state(run) == ["vm/100 interrupted", "ct/101 skipped", "vm/102 skipped"]
    assert [task["exitstatus"] for task in host.pve.tasks.values()] == ["interrupted by signal"]
    assert _read(web)["status"] == "pulled" and not host.dead  # dead mount removed
    assert _codes(session_factory)[-1] == "disk_pulled_during_copy"
    assert {call.args[0] for call in emitted.call_args_list} == {"unsafe_removal", "run_interrupted"}
    with session_factory() as db:
        assert db.query(ActivityEvent).filter_by(action="unsafe_removal").count() == 1
        assert db.query(DirectCopy).filter_by(guest="vm/100").one().clean_pending
    assert "clean-dump" not in host.kinds()
    # Plugged back and mounted: only the file of that task goes.
    assert any(name.endswith(".dat") for name in kept)
    host.files.update(kept, **{"notes.txt": 3})
    host.present = True
    with session_factory() as db:  # what the next report of the agent does
        disk = db.get(ExternalDisk, 1)
        disk.connected, disk.presence_state, disk.handoff_status = True, "present", None
        db.commit()
    assert web.post("/api/v1/disks/1/direct/mount").status_code == 202
    # Its log explains the interruption: it stays until the next good backup.
    assert {name.rsplit(".", 1)[-1] for name in host.files} == {"txt", "log"}
    with session_factory() as db:
        assert db.query(DirectCopy).filter_by(clean_pending=True).count() == 0


@pytest.mark.parametrize("plan", ["fail", "full", "silent"])
@pytest.mark.parametrize("guest", ["vm/100", "ct/101", "vm/102"])
def test_the_copy_ends_as_the_disk_is_pulled_out(web, host, vzd, session_factory, guest, plan):  # noqa: F811
    kind = "lxc" if guest.startswith("ct/") else "qemu"
    vmid = guest.split("/")[1]

    def pull():
        host.files.clear()
        host.present, host.mounted, host.dead = False, False, True
        host.pve.guests[f"{kind}/{vmid}"]["lock"] = "backup"  # vzdump could not unlock it

    vzd.plan, vzd.at = {guest: plan}, {(guest, 3 if plan == "silent" else 2): pull}
    run = _last(web, auto_eject_after_success=True)
    assert (run["status"], run["current_step"], run["interrupted"]) == ("failed", "disk_pulled", "during_copy")
    states = dict(state.split() for state in _state(run))
    assert states.pop(guest) == "interrupted" and set(states.values()) <= {"done", "skipped"}
    line = next(entry for entry in _entries(session_factory) if entry["code"] == "copy_guest_locked")
    assert line["params"] == {"guest": guest, "command": f"{'pct' if kind == 'lxc' else 'qm'} unlock {vmid}"}
    with session_factory() as db:
        copy = db.query(DirectCopy).filter_by(guest=guest).one()
        assert copy.clean_pending and copy.finished_at
    assert "clean-dump" not in host.kinds()


def test_the_lock_is_said_when_the_disk_leaves_meanwhile(web, host, vzd, session_factory, monkeypatch):  # noqa: F811
    """The watch sees the removal while the run waits for Proxmox to unlock."""
    vzd.plan = {"vm/100": "locked"}
    active = direct_backup.ProxmoxClient.list_tasks

    def meanwhile(self, *args, **kwargs):
        if kwargs.get("source") == "active" and kwargs.get("vmid") and host.present:
            host.present, host.mounted, host.dead = False, False, True
            with session_factory() as db:
                direct_disks.pulled(db, db.get(ExternalDisk, 1))
        return active(self, *args, **kwargs)

    monkeypatch.setattr(direct_backup.ProxmoxClient, "list_tasks", meanwhile)
    assert _last(web)["current_step"] == "disk_pulled"
    assert "copy_guest_locked" in _codes(session_factory)


def test_the_steps_of_this_mode_never_look_like_a_pbs_datastore(web, vzd):  # noqa: F811
    from app.models import ExternalBackupRun
    from app.services.disk_presence import run_reached_datastore

    assert not run_reached_datastore(ExternalBackupRun(current_step="cleanup", stdout_log="[2026-12-24T10:00:00Z] cleanup: x"))


def test_a_disk_prepared_again_is_never_cleaned_for_an_older_run(web, host, vzd, session_factory):  # noqa: F811
    vzd.plan = {"vm/100": "fail"}
    _last(web)
    with session_factory() as db:
        copy = db.query(DirectCopy).filter_by(guest="vm/100").one()
        copy.clean_pending, copy.partuuid = True, "another-volume"
        db.commit()
        asked = host.kinds().count("clean-dump")
        direct_disks.reconcile(db)
        db.expire_all()
        assert not copy.clean_pending and host.kinds().count("clean-dump") == asked


# --- restarts --------------------------------------------------------------------------------------------------
class PboStops(BaseException):
    """The process of PBO dies: nothing else of it runs."""


def _die(*_):
    raise PboStops


def _stop_pbo(web, **body):  # noqa: F811
    with pytest.raises(PboStops):
        _start(web, **body)
    direct_disks._running.clear()


@pytest.mark.parametrize("at", [("vm/100", 1), ("ct/101", 2)])
def test_pbo_restarts_during_a_copy_and_never_starts_it_twice(web, vzd, session_factory, at):  # noqa: F811
    vzd.at = {at: _die}
    _stop_pbo(web)
    assert direct_backup.resume_runs(session_factory) == [1]
    run = _get(web)
    assert run["status"] == "success" and _state(run) == ["vm/100 done", "ct/101 done", "vm/102 done"]
    assert [data["vmid"] for data in vzd.seen] == ["100", "101", "102"]
    codes = _codes(session_factory)
    assert "run_resumed" in codes and "copy_followed_again" in codes
    texts = [entry["text"] for entry in _entries(session_factory) if entry["source"] == "proxmox"]
    assert [text for text in texts if text.startswith("Starting Backup of VM")] == ["Starting Backup of VM 100 (qemu)", "Starting Backup of VM 101 (lxc)", "Starting Backup of VM 102 (qemu)"]


def test_the_answer_of_proxmox_was_lost_but_the_task_started(web, host, vzd):  # noqa: F811
    vzd.start("100", "local", user="root@pam")  # not PBO's: never adopted
    vzd.lose_answer = True
    assert _last(web)["status"] == "success"
    assert [data["vmid"] for data in vzd.seen] == ["100", "101", "102"] and len(host.pve.tasks) == 4


def test_pbo_stops_between_the_request_and_the_answer(web, host, vzd, session_factory):  # noqa: F811
    host.pve.launch = lambda data: _die(vzd.launch(data))
    _stop_pbo(web)
    host.pve.launch = vzd.launch
    direct_backup.resume_runs(session_factory)
    assert [data["vmid"] for data in vzd.seen] == ["100", "101", "102"] and _finished(host) == {"100", "101", "102"}


def test_the_host_restarts_during_a_copy(web, host, vzd, session_factory):  # noqa: F811
    vzd.at = {("vm/100", 2): _die}
    _stop_pbo(web)
    task = next(iter(host.pve.tasks.values()))
    task["status"], task["exitstatus"] = "stopped", "unexpected status"
    host.pve.uptime, host.mounted = 1, False
    with patch.object(direct_backup.time, "time", lambda: vzd.clock + 60):
        direct_backup.resume_runs(session_factory)
    run = _get(web)
    assert run["current_step"] == "copy_host_restarted" and _state(run) == ["vm/100 failed", "ct/101 skipped", "vm/102 skipped"]
    assert _codes(session_factory)[-1] == "copy_host_restarted"
    with session_factory() as db:
        direct_disks.reconcile(db)
    assert _read(web)["direct_disk"]["state"] == "locked" and _unfinished(host)
    assert web.post("/api/v1/disks/1/direct/mount").status_code == 202
    assert not _unfinished(host)
    assert _last(web)["status"] == "success"


def test_the_agent_and_proxmox_restart_during_a_copy(web, host, vzd, monkeypatch):  # noqa: F811
    monkeypatch.setattr(direct_backup, "PROXMOX_PATIENCE", 5)
    calls = {"n": 0}
    read = host.pve._read

    def flaky(path):
        if "/tasks/" in path:
            calls["n"] += 1
            host.error = DOWN if calls["n"] in (9, 10) else None
            if 3 <= calls["n"] <= 6:
                raise httpx.ConnectError("refused")
        return read(path)

    monkeypatch.setattr(host.pve, "_read", flaky)
    assert _last(web)["status"] == "success" and len(vzd.seen) == 3


def test_proxmox_never_answers_again(web, host, vzd, session_factory):  # noqa: F811
    vzd.at = {("vm/100", 2): lambda: setattr(host.pve, "down", True)}
    run = _last(web)
    assert run["current_step"] == "copy_proxmox_unreachable" and run["failed_groups"][0]["code"] == "unreachable"
    assert _codes(session_factory)[-1] == "copy_proxmox_unreachable"


# --- the disk: locked, ejected ------------------------------------------------------------------------------------
def test_the_run_unlocks_and_mounts_the_disk_itself(web, host, vzd, session_factory):  # noqa: F811
    _eject_and_replug(web, session_factory)
    assert _read(web)["direct_disk"]["state"] == "locked"
    assert _last(web)["status"] == "success" and host.mounted


def test_a_disk_that_cannot_be_mounted_fails_the_run_with_the_reason(web, host, vzd, session_factory):  # noqa: F811
    _eject_and_replug(web, session_factory)
    host.fail["mount"] = {"error_code": "key_refused", "message": "The key does not open the disk.", "params": {}}
    run = _last(web)
    assert run["current_step"] == "direct_mount_failed" and "The key does not open the disk." in run["message"] and vzd.seen == []


def test_an_ejected_disk_is_refused_like_in_pbs_mode(web, vzd):  # noqa: F811
    web.post("/api/v1/disks/1/eject")
    answer = _start(web)
    assert answer.status_code == 409 and answer.json()["detail"]["code"] == "disk_ejected"


def test_eject_is_refused_during_a_copy(web, host, vzd):  # noqa: F811
    answers = []
    vzd.at = {("vm/100", 2): lambda: answers.append(web.post("/api/v1/disks/1/eject"))}
    assert _last(web)["status"] == "success"
    assert answers[0].status_code == 409 and answers[0].json()["detail"]["code"] == "run_active" and host.mounted


def test_automatic_eject_belongs_to_the_run(web, host, vzd, session_factory):  # noqa: F811
    with patch("app.services.notifications.emit") as emitted:
        run = _last(web, auto_eject_after_success=True)
    assert run["status"] == "success" and not host.mounted and _read(web)["status"] == "ejected"
    assert _codes(session_factory)[-5:] == ["copy_summary", "direct_storage_disabled", "direct_unmounting", "direct_unmounted", "auto_ejected"]
    assert [call.args[0] for call in emitted.call_args_list] == ["run_success"]
    with session_factory() as db:
        assert db.query(ExternalBackupRun).count() == 1


def test_a_failed_automatic_eject_does_not_fail_the_backup(web, host, vzd, session_factory):  # noqa: F811
    host.fail["unmount"] = {"error_code": "disk_in_use", "message": "The disk is in use.", "params": {"users": []}}
    run = _last(web, auto_eject_after_success=True)
    assert run["status"] == "success" and _codes(session_factory)[-1] == "auto_eject_failed"
    assert _read(web)["direct_disk"]["storage_enabled"] and host.pve.storages[STORAGE]["disable"] == 0


def test_pbo_restarts_during_the_automatic_eject(web, host, vzd, session_factory):  # noqa: F811
    unmount, host.unmount = host.unmount, _die
    _stop_pbo(web, auto_eject_after_success=True)
    host.unmount = unmount
    with session_factory() as db:
        direct_disks.reconcile(db)  # leaves the eject to its run
        assert host.mounted
    direct_backup.resume_runs(session_factory)
    assert _get(web)["status"] == "success" and not host.mounted and _read(web)["status"] == "ejected" and len(vzd.seen) == 3


def test_a_vzdump_started_outside_pbo_prevents_the_eject_and_a_backup(web, host, vzd):  # noqa: F811
    upid = vzd.start("102", STORAGE, user="root@pam")
    host.pve.tasks[upid]["log"] = [f"INFO: starting new backup job: vzdump 102 100 --mode snapshot --storage {STORAGE}"]
    refused = web.post("/api/v1/disks/1/eject")
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "disk_in_use" and host.mounted
    assert host.pve.storages[STORAGE]["disable"] == 0  # nothing was touched
    assert _start(web).json()["detail"]["code"] == "storage_busy"
    host.pve.tasks[upid]["log"] = ["INFO: starting new backup job: vzdump 102 --storage local"]
    assert _start(web).status_code == 200


# --- room, warnings ---------------------------------------------------------------------------------------------------
def _readiness(web):  # noqa: F811
    return web.get("/api/v1/external-backups/readiness/1").json()


def test_readiness_of_a_disk_never_used(web, vzd):  # noqa: F811
    answer = _readiness(web)
    assert answer["ready"] and answer["reasons"] == [] and answer["warnings"] == []
    estimate = answer["estimate"]
    assert not estimate["known"] and estimate["needed_bytes"] == 14 * GIB and estimate["free_bytes"] == 1999 * GIB
    assert [(machine["group"], machine["maximum"]) for machine in estimate["machines"]] == [("vm/100", True), ("ct/101", True), ("vm/102", True)]
    assert estimate["machines"][0]["excluded"] == [{"volume": "scsi1", "path": "tank:vm-100-disk-1", "reason": "no_backup"}]
    assert [item["reason"] for item in estimate["machines"][1]["excluded"]] == ["bind_mount", "no_backup"]


def test_readiness_follows_the_disk(web, session_factory, vzd):  # noqa: F811
    _eject_and_replug(web, session_factory)
    assert _read(web)["direct_disk"]["state"] == "locked" and _readiness(web)["ready"]  # the run opens it
    assert web.post("/api/v1/disks/1/direct/mount").status_code == 202
    web.post("/api/v1/disks/1/eject")
    assert [item["code"] for item in _readiness(web)["reasons"]] == ["disk_ejected"]


def test_an_allocated_size_only_warns_a_real_copy_refuses(web, host, vzd):  # noqa: F811
    host.total = host.used + 10 * GIB
    answer = _readiness(web)
    assert answer["ready"] and [item["code"] for item in answer["warnings"]] == ["space_may_be_short"]
    assert _last(web)["status"] == "success"  # 7 GiB written
    answer = _readiness(web)
    assert [item["code"] for item in answer["reasons"]] == ["insufficient_space"] and answer["estimate"]["known"]
    before = dict(host.files)
    refused = _start(web)
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "insufficient_space"
    assert host.files == before


def test_readiness_when_something_is_missing(web, host, vzd):  # noqa: F811
    from app.services.backup_readiness import reset_version_cache

    host.capabilities = ["direct-disk"]
    reset_version_cache()
    assert [item["code"] for item in _readiness(web)["reasons"]] == ["host_agent_outdated"]
    host.capabilities.append("direct-disk-clean-dump")
    reset_version_cache()
    assert [item["code"] for item in _readiness(web)["reasons"]] == ["host_agent_outdated"]
    host.capabilities.append("direct-disk-verify")
    reset_version_cache()
    host.pve.down = True
    assert [item["code"] for item in _readiness(web)["reasons"]] == ["pve_unreachable"]
    host.pve.down = False
    host.pve.guests.clear()  # configurations not readable: the size of the inventory
    guest_volumes.reset_cache()
    assert _readiness(web)["estimate"]["needed_bytes"] == 30 * GIB


def test_no_machine_to_copy(web, vzd, session_factory):  # noqa: F811
    with session_factory() as db:
        db.query(VirtualMachine).delete()
        db.commit()
    assert _start(web).json()["detail"]["code"] == "no_guest_to_copy"


# --- contents ---------------------------------------------------------------------------------------------------------
def test_contents_coverage_and_resources(web, host, vzd):  # noqa: F811
    assert web.get("/api/v1/overview").json()["protected_vms"] == 0
    vzd.plan = {"vm/102": "fail"}
    _last(web)
    assert web.get("/api/v1/overview").json()["protected_vms"] == 2
    vzd.plan = {}
    _last(web)
    host.files["vzdump-qemu-100-2020_01_01-00_00_00.vma.zst"] = 3 * GIB  # added by hand
    assert web.post("/api/v1/disks/1/contents/refresh").status_code == 200
    web.post("/api/v1/disks/1/eject")
    items = {item["group"]: item for item in web.get("/api/v1/disks/1/contents").json()["items"]}  # readable unplugged
    assert {group: (item["versions"], item["foreign"], item["size_bytes"]) for group, item in items.items()} == {
        "vm/100": (3, 1, 4 * GIB), "ct/101": (2, 0, 2 * GIB), "vm/102": (1, 0, GIB),
    }  # fmt: skip
    assert items["vm/100"]["oldest"].startswith(("2019-12-31", "2020-01-01")) and items["vm/100"]["name"] == "machine-100"
    overview = web.get("/api/v1/overview").json()
    assert (overview["protected_vms"], overview["coverage_percent"]) == (3, 100)
    machine = next(vm for vm in web.get("/api/v1/vms").json() if vm["external_id"] == "102")
    assert machine["last_external_copy_at"] and [copy["disk_name"] for copy in machine["external_copies"]] == [NAME]


def test_a_copy_deleted_by_hand_is_no_longer_announced(web, host, vzd):  # noqa: F811
    _last(web)
    host.files.clear()
    assert web.post("/api/v1/disks/1/contents/refresh").json()["items"] == []
    assert web.get("/api/v1/overview").json()["protected_vms"] == 0
    assert all(not vm["external_copies"] and not vm["last_external_copy_at"] for vm in web.get("/api/v1/vms").json())


def test_contents_need_a_mounted_disk(web, vzd):  # noqa: F811
    web.post("/api/v1/disks/1/eject")
    answer = web.post("/api/v1/disks/1/contents/refresh")
    assert (answer.status_code, answer.json()["detail"]["code"]) == (409, "contents_not_mounted")


def test_the_copies_outlive_their_run(web, vzd):  # noqa: F811
    _last(web)
    assert web.delete("/api/v1/external-backups/runs/1").status_code == 204
    assert web.post("/api/v1/disks/1/contents/refresh").status_code == 200
    assert [item["foreign"] for item in web.get("/api/v1/disks/1/contents").json()["items"]] == [0, 0, 0]


def test_the_hour_that_exists_twice():
    """2026-10-25 in Paris: 02:30 happens at 00:30 and at 01:30 UTC."""
    first = int(datetime.fromisoformat("2026-10-25T00:30:00+00:00").timestamp())
    second = first + 3600

    def copy(started):
        end = datetime.utcfromtimestamp(started) + timedelta(minutes=5)
        return DirectCopy(upid=f"UPID:pve1:00001000:0000ABCD:{started:08X}:vzdump:100:pbo@pve!pbo:", finished_at=end)

    item = {"volid": f"{STORAGE}:backup/vzdump-qemu-100-2026_10_25-02_30_00.vma.zst", "ctime": first}
    assert direct_contents.backup_time(item, copy(first), "Europe/Paris") == first
    assert direct_contents.backup_time(item, copy(second), "Europe/Paris") == second  # PBO knows when it ran
    assert direct_contents.backup_time(item, None, "Europe/Paris") == first
    assert direct_contents.backup_time({"volid": item["volid"]}, None, "Europe/Paris") == first  # no ctime
    winter = {"volid": f"{STORAGE}:backup/vzdump-lxc-101-2026_12_24-10_00_00.tar.zst"}
    assert direct_contents.backup_time(winter, None, "Europe/Paris") == int(datetime.fromisoformat("2026-12-24T09:00:00+00:00").timestamp())


# --- vzdump: names, logs ---------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "name",
    [
        "vzdump-qemu-101-2026_12_24-10_00_00.vma.zst",  # another machine
        "vzdump-lxc-100-2026_12_24-10_00_00.tar.zst",  # another kind
        "../../etc/passwd",
        "vzdump-qemu-100-2026_12_24-10_00_00.vma.zst.sh",
        "vzdump-qemu-100-*.vma.zst",
    ],
)
def test_a_name_that_is_not_the_one_of_the_task_is_ignored(name):
    log = vzdump.TaskLog("100", True)
    log.feed(f"INFO: creating vzdump archive '/mnt/pbo/x/dump/{name}'")
    assert log.file_name is None and log.unfinished == []


def test_what_the_log_of_a_task_says():
    log = vzdump.TaskLog("100", True)
    log.feed("INFO: Backup started at 2026-12-24 10:00:01")
    assert "vzdump-qemu-100-2026_12_24-10_00_01.vma.dat" in log.unfinished and "vzdump-qemu-100-2026_12_24-09_59_59.tmp" in log.unfinished
    log.feed("INFO: creating vzdump archive '/mnt/pbo/x/dump/vzdump-qemu-100-2026_12_24-10_00_00.vma.zst'")
    assert log.unfinished == ["vzdump-qemu-100-2026_12_24-10_00_00.vma.dat", "vzdump-qemu-100-2026_12_24-10_00_00.tmp"]
    log.feed("INFO: zstd: error 70 : Write error : cannot write block : No space left on device")
    assert log.disk_full and log.errors == []
    for line in ("INFO: VM Name: web", "INFO: CT Name: db", "INFO: include disk 'scsi0' 'x'", "INFO: hook output token=abc", "INFO:  12% (1 GiB of 2 GiB) in 3s, read: 1 MiB/s"):
        assert vzdump.journal_line(line) is None
    assert vzdump.journal_line("WARN: something   odd") == "WARN: something odd"


@pytest.mark.parametrize(
    ("is_vm", "config", "allocated", "excluded"),
    [
        (True, {"scsi0": "a:vm-1,size=32G", "virtio1": "a:vm-2,backup=no,size=1T", "ide2": "local:iso/x.iso,media=cdrom"}, 32 * GIB, ["virtio1 no_backup"]),
        (True, {"hostpci0": "0000:01:00", "usb0": "host=1-2", "usb1": "spice"}, None, ["hostpci0 device", "usb0 device"]),
        (
            False,
            {"rootfs": "a:1,size=8G", "mp0": "a:2,mp=/d,size=2G,backup=1", "mp1": "a:3,mp=/e,size=9G", "mp2": "/dev/sdx,mp=/f", "mp3": "/srv,mp=/g,backup=1", "dev0": "/dev/dri/card0"},
            10 * GIB,
            ["dev0 device", "mp1 no_backup", "mp2 device", "mp3 bind_mount"],
        ),
        (False, {"rootfs": "a:1,size=8G", "lxc": [["lxc.mount.entry", "/tank/m mnt/m none bind"], ["lxc.apparmor.profile", "x"]]}, 8 * GIB, ["lxc.mount.entry bind_mount"]),
    ],
)
def test_what_proxmox_leaves_out(is_vm, config, allocated, excluded):
    found = guest_volumes.read(config, is_vm=is_vm)
    assert found.allocated == allocated and [f"{item['volume']} {item['reason']}" for item in found.excluded] == excluded


def test_one_machine_can_be_backed_up_alone(web, vzd):  # noqa: F811
    """What the disk sheet offers for a damaged backup."""
    run = _last(web, vm_groups=["ct/101"])
    assert run["status"] == "success"
    assert [(item["group"], item["verified_at"]) for item in run["machines"]] == [("ct/101", None)]
    assert _start(web, vm_groups=["ct/101; reboot"]).status_code == 422
