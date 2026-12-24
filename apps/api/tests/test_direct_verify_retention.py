"""Phase 8.4.1, BACKUP_MODE=direct: machines deleted in Proxmox, partial failures,
verification, retention. Proxmox and the host agent are simulated at the network
(test_direct_mode.py, vzdump_fake.py); the reading of the files is tested with the
agent (apps/agent/tests/test_verify_dump.py). Plannings: test_direct_planning.py."""

import json
import random
import time
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from test_direct_backup import (  # noqa: F401 - fixtures
    STORAGE,
    _codes,
    _die,
    _get,
    _last,
    _start,
    _state,
    _stop_pbo,
    vzd,
)
from test_direct_mode import _read, host, web  # noqa: F401 - fixtures
from vzdump_fake import GIB

from app.models import BackupRunStatus, DirectCopy, ExternalBackupMode, ExternalBackupRun, ExternalDisk, VirtualMachine
from app.services import direct_backup, direct_retention
from app.services.engines.base import RunContext

PARIS = ZoneInfo("Europe/Paris")
DAY = 86400


def _old(db, host, guest: str, when: int, *, size=GIB, on_disk=True, **values) -> DirectCopy:  # noqa: F811
    """A backup PBO made earlier, as its run left it."""
    kind, vmid = guest.split("/")
    label, ext = ("qemu", "vma") if kind == "vm" else ("lxc", "tar")
    name = f"vzdump-{label}-{vmid}-{datetime.fromtimestamp(when, PARIS):%Y_%m_%d-%H_%M_%S}.{ext}.zst"
    at = datetime.utcfromtimestamp(when)
    copy = DirectCopy(**{
        "disk_id": 1, "partuuid": db.get(ExternalDisk, 1).direct.partuuid, "position": 0, "guest": guest, "name": "m", "status": "done",
        "log_line": 0, "clean_pending": False, "upid": f"UPID:pve1:00001000:0000ABCD:{when:08X}:vzdump:{vmid}:pbo@pve!pbo:",
        "file_name": name, "size_bytes": size, "started_at": at, "launching_at": at, "finished_at": at + timedelta(minutes=5), **values,
    })  # fmt: skip
    db.add(copy)
    db.commit()
    host.pve.tasks[copy.upid] = {"vmid": vmid, "kind": label, "storage": STORAGE, "status": "stopped", "exitstatus": "OK", "frame": 9, "log": []}
    if on_disk:
        host.files[name] = size
    return copy


def _history(session_factory, host, *days, guests=("vm/100", "ct/101", "vm/102"), **values) -> dict[str, list[str]]:  # noqa: F811
    """One backup of each machine, that many days ago; their names, oldest first."""
    names: dict[str, list[str]] = {guest: [] for guest in guests}
    now = int(time.time())
    with session_factory() as db:
        for ago in sorted(days, reverse=True):
            for guest in guests:
                names[guest].append(_old(db, host, guest, now - ago * DAY, **values).file_name)
    return names


def _keep(web, last):  # noqa: F811
    answer = web.patch("/api/v1/disks/1", json={"retention": {"keep_last": last}})
    assert answer.status_code == 200, answer.json()


def _verify(web) -> dict:  # noqa: F811
    answer = web.post("/api/v1/disks/1/verify", json={"confirmation": True})
    assert answer.status_code == 200, answer.json()
    return _get(web, answer.json()["run_id"])


def _damaged(web) -> list[tuple[str, str]]:  # noqa: F811
    return [(item["group"], item["kind"]) for item in _read(web)["damaged_snapshots"] or []]


# --- A2: machines deleted in Proxmox -----------------------------------------------------------------
def test_the_inventory_is_read_at_the_start_of_each_backup(web, host, vzd, session_factory):  # noqa: F811
    del host.pve.guests["qemu/102"]
    host.pve.guests["qemu/103"] = {"scsi0": "local-lvm:vm-103-disk-0,size=1G"}
    run = _last(web)
    assert run["status"] == "success" and _state(run) == ["vm/100 done", "ct/101 done", "vm/103 done"]
    with session_factory() as db:
        assert db.query(VirtualMachine).filter_by(external_id="102").one().removed_at


def test_an_inventory_that_cannot_be_read_says_so_and_uses_the_known_list(web, host, vzd, session_factory):  # noqa: F811
    host.pve.inventory_down = True
    run = _last(web)
    assert run["status"] == "success" and len(run["machines"]) == 3
    assert "copy_inventory_known" in _codes(session_factory)
    with session_factory() as db:
        assert db.query(VirtualMachine).filter(VirtualMachine.removed_at.is_not(None)).count() == 0


@pytest.mark.parametrize("last_moment", [False, True])
def test_a_machine_deleted_during_the_backup_is_skipped_not_failed(web, host, vzd, session_factory, last_moment):  # noqa: F811
    _history(session_factory, host, 3, 2, 1, guests=["vm/102"])
    _keep(web, 1)

    def delete():
        del host.pve.guests["qemu/102"]

    if last_moment:  # between the question of PBO and vzdump
        launch = host.pve.launch

        def refuse(data):
            if data["vmid"] == "102":
                delete()
                raise RuntimeError("HTTP 500: unable to find VM '102'")
            return launch(data)

        host.pve.launch = refuse
    else:
        vzd.at = {("vm/100", 1): delete}
    run = _last(web)
    assert run["status"] == "success" and _state(run) == ["vm/100 done", "ct/101 done", "vm/102 skipped"]
    assert run["machines"][2]["code"] == "guest_gone" and "copy_guest_gone" in _codes(session_factory)
    assert host.pve.deleted() == []  # its backups are the last ones that will ever exist


def test_a_number_used_again_by_a_container_keeps_both_histories(web, host, vzd):  # noqa: F811
    _last(web)
    del host.pve.guests["qemu/102"]
    host.pve.guests["lxc/102"] = {"rootfs": "local-lvm:vm-102-disk-0,size=4G"}
    _keep(web, 1)
    run = _last(web)
    assert _state(run) == ["vm/100 done", "ct/101 done", "ct/102 done"]
    assert not any("-qemu-102-" in name for name in host.pve.deleted())
    assert {"vm/102", "ct/102"} <= {item["group"] for item in web.get("/api/v1/disks/1/contents").json()["items"]}
    machines = [vm for vm in web.get("/api/v1/vms").json() if vm["external_id"] == "102"]
    assert [vm["vm_type"].lower() for vm in machines] == ["ct"] and machines[0]["last_backup_at"]


# --- A3: a partial failure --------------------------------------------------------------------------------
def test_a_partial_failure_still_verifies_cleans_up_and_ejects(web, host, vzd, session_factory):  # noqa: F811
    names = _history(session_factory, host, 3, 2, 1)
    _keep(web, 1)
    vzd.plan = {"ct/101": "fail"}
    with patch("app.services.notifications.emit") as emitted:
        run = _last(web, verify_after_backup=True, auto_eject_after_success=True)
    assert (run["status"], run["current_step"]) == ("failed", "copy_partial")
    assert _state(run) == ["vm/100 done", "ct/101 failed", "vm/102 done"]
    assert [machine["verify_result"] for machine in run["machines"]] == ["ok", None, "ok"]
    assert set(host.pve.deleted()) == {*names["vm/100"], *names["vm/102"]}  # the container keeps everything
    assert not host.mounted and _read(web)["status"] == "ejected"
    codes = _codes(session_factory)
    order = [codes.index(code) for code in ("contents_updated", "read_back_start", "retention_applying", "auto_ejected", "copy_partial")]
    assert order == sorted(order) and "retention_untouched_not_copied" in codes and "copy_summary" not in codes
    event = emitted.call_args_list[-1]
    assert event.args[0] == "run_failed" and "ejected" in event.kwargs["params"]


@pytest.mark.parametrize("why", ["cancelled", "unreachable"])
def test_no_automatic_eject_after_a_cancel_or_while_a_copy_may_run(web, host, vzd, why):  # noqa: F811
    def stop():
        if why == "cancelled":
            web.post("/api/v1/external-backups/runs/1/cancel")
        else:
            host.pve.down = True

    vzd.at = {("ct/101", 2): stop}
    run = _last(web, auto_eject_after_success=True, verify_after_backup=True)
    assert run["status"] == "failed" and run["current_step"] in {"cancelled", "copy_proxmox_unreachable"}
    assert host.mounted and "unmount" not in host.kinds() and host.pve.deleted() == []


# --- B: verification -----------------------------------------------------------------------------------------
@pytest.mark.parametrize(("verdict", "code"), [
    (("damaged", "archive_unreadable"), "read_back_archive_unreadable"),
    (("damaged", "archive_invalid"), "read_back_archive_invalid"),
    (("read_error", "read_error"), "read_back_error"),
])  # fmt: skip
def test_a_bad_copy_is_marked_everywhere_and_never_deleted_alone(web, host, vzd, session_factory, verdict, code):  # noqa: F811
    _history(session_factory, host, 2, 1)
    _keep(web, 1)
    host.verdict["100"] = verdict
    with patch("app.services.notifications.emit") as emitted:
        run = _last(web, verify_after_backup=True)
    assert (run["status"], run["current_step"]) == ("failed", "copy_damaged")
    codes = _codes(session_factory)
    assert code in codes and "retention_untouched_damaged" in codes and codes[-1] == "read_back_bad"
    assert not any("-100-" in name for name in host.pve.deleted()) and any("-102-" in name for name in host.pve.deleted())
    assert emitted.call_args_list[-1].args[0] == "verify_failed"
    assert _damaged(web) == [("vm/100", verdict[0])]
    machine = next(vm for vm in web.get("/api/v1/vms").json() if vm["external_id"] == "100")
    # The good backup of yesterday is the last one that counts.
    assert datetime.fromisoformat(machine["last_backup_at"]).replace(tzinfo=None) < datetime.utcnow() - timedelta(hours=12)
    assert machine["external_copies"][0]["damaged"] == 1
    assert "damaged_versions" in [item["code"] for item in web.get("/api/v1/disks/alerts").json()]


def test_a_machine_with_only_a_damaged_copy_is_not_protected(web, host, vzd):  # noqa: F811
    host.verdict["100"] = ("damaged", "archive_unreadable")
    _last(web, verify_after_backup=True)
    assert web.get("/api/v1/overview").json()["protected_vms"] == 2


def test_the_operator_deletes_a_damaged_copy(web, host, vzd):  # noqa: F811
    host.verdict["100"] = ("damaged", "archive_unreadable")
    _last(web, verify_after_backup=True)
    item = _read(web)["damaged_snapshots"][0]
    refused = web.delete("/api/v1/disks/1/copies/2")
    assert (refused.status_code, refused.json()["detail"]["code"]) == (409, "copy_not_damaged")
    assert web.delete("/api/v1/disks/1/copies/99").status_code == 404
    path = f"/api/v1/disks/1/copies/{item['copy_id']}"
    host.pve.protected = {item["file"]}
    assert web.delete(path).json()["detail"]["code"] == "copy_protected"
    host.pve.protected = set()
    assert web.delete(path).status_code < 300
    assert host.pve.deleted() == [item["file"]] and item["file"] not in host.files and _damaged(web) == []


@pytest.mark.parametrize("cause", ["file_changed", "tool_missing"])
def test_an_unknown_result_is_neither_good_nor_damaged(web, host, vzd, session_factory, cause):  # noqa: F811
    names = _history(session_factory, host, 2, 1)
    _keep(web, 1)
    host.verdict["100"] = ("unverified", cause)
    run = _last(web, verify_after_backup=True)
    assert run["status"] == "success" and run["machines"][0]["verify_result"] == "unverified"
    assert _damaged(web) == [] and not set(names["vm/100"]) & set(host.pve.deleted())
    codes = _codes(session_factory)
    assert f"read_back_unknown_{cause}" in codes and "retention_untouched_unverified" in codes


def test_the_agent_restarts_during_a_verification(web, host, vzd):  # noqa: F811
    host.steps, restarted = 3, []
    verify = host.verify

    def restart(payload):
        answer = verify(payload)
        if answer["status"] == "running" and not restarted:
            restarted.append(1)
            host.checks.clear()  # the new agent starts the reading again
            host.started += 1
        return answer

    host.verify = restart
    run = _last(web, verify_after_backup=True)
    assert restarted and {machine["verify_result"] for machine in run["machines"]} == {"ok"}


def test_a_reading_always_interrupted_is_never_damage(web, host, vzd):  # noqa: F811
    verify = host.verify
    host.verify = lambda payload: {**verify(payload), "status": "done", "result": "unverified", "code": "test_interrupted", "sha256": None}
    run = _last(web, verify_after_backup=True)
    assert run["status"] == "success" and {machine["verify_result"] for machine in run["machines"]} == {"unverified"}
    assert len({payload["job"] for name, payload in host.calls if name == "verify"}) == 9  # three attempts each


def test_pbo_restarts_during_a_verification(web, host, vzd, session_factory):  # noqa: F811
    host.before_check = lambda name: _die() if "-101-" in name else None
    _stop_pbo(web, verify_after_backup=True)
    host.before_check = lambda name: None
    assert direct_backup.resume_runs(session_factory) == [1]
    run = _get(web)
    assert run["status"] == "success" and {machine["verify_result"] for machine in run["machines"]} == {"ok"}
    assert len(vzd.seen) == 3
    read = [payload["name"].split("-")[2] for name, payload in host.calls if name == "verify"]
    assert read.count("100") == 1  # already read before the stop


def test_verify_the_disk_covers_every_backup_of_pbo(web, host, vzd, session_factory):  # noqa: F811
    """Also the ones made before the verification existed: they get a checksum."""
    _history(session_factory, host, 3, 2)
    host.files["vzdump-qemu-100-2020_01_01-00_00_00.vma.zst"] = GIB  # added by hand
    run = _verify(web)
    assert run["status"] == "success" and run["kind"] == "verify" and vzd.seen == []
    with session_factory() as db:
        assert [(copy.verify_result, len(copy.sha256)) for copy in db.query(DirectCopy)] == [("ok", 64)] * 6
    codes = _codes(session_factory)
    assert "read_back_foreign" in codes and "read_back_result" in codes and host.mounted
    with session_factory() as db:
        db.query(DirectCopy).first().sha256 = "0" * 64  # as if one byte had changed since the first reading
        db.commit()
    assert _verify(web)["current_step"] == "copy_damaged" and "read_back_checksum_mismatch" in _codes(session_factory)
    assert None not in [payload["sha256"] for name, payload in host.calls if name == "verify"][-6:]


def test_a_verification_shows_its_progress_and_can_be_cancelled(web, host, vzd, session_factory):  # noqa: F811
    _history(session_factory, host, 2)
    host.steps, seen = 3, []
    verify = host.verify

    def follow(payload):
        run = _get(web)
        seen.append((run["progress_percent"], [machine["group"] for machine in run["machines"]], run["cancellable"]))
        if len(seen) == 3:
            web.post("/api/v1/external-backups/runs/1/cancel")
        return verify(payload)

    host.verify = follow
    run = _verify(web)
    assert (run["status"], run["current_step"]) == ("failed", "cancelled")
    assert seen[-1][0] and seen[-1][1] == ["vm/100", "ct/101", "vm/102"] and seen[-1][2]
    assert "verify-cancel" in host.kinds() and _damaged(web) == []


def test_an_interrupted_verification_does_not_clear_a_damaged_copy(web, host, vzd):  # noqa: F811
    host.verdict["100"] = ("damaged", "archive_unreadable")
    _last(web, verify_after_backup=True)
    host.verdict["100"] = ("unverified", "test_interrupted")
    _verify(web)
    assert _damaged(web) == [("vm/100", "damaged")]


def test_the_disk_is_pulled_out_during_a_verification(web, host, vzd, session_factory):  # noqa: F811
    _history(session_factory, host, 3, 2, 1)
    _keep(web, 1)

    def pull(name):
        host.present, host.mounted, host.dead = False, False, True

    host.before_check = pull
    run = _last(web, verify_after_backup=True, auto_eject_after_success=True)
    assert (run["status"], run["current_step"], run["interrupted"]) == ("failed", "disk_pulled", "after_copy")
    assert _read(web)["status"] == "pulled" and _damaged(web) == [] and host.pve.deleted() == []
    with session_factory() as db:  # plugged back in: a complete verification answers the question
        disk = db.get(ExternalDisk, 1)
        assert disk.verify_recommended
        disk.connected, disk.presence_state, disk.handoff_status = True, "present", None
        db.commit()
    host.present, host.dead, host.before_check = True, False, lambda name: None
    assert "verify_recommended" in [item["code"] for item in web.get("/api/v1/disks/alerts").json()]
    assert _verify(web)["status"] == "success"
    with session_factory() as db:
        assert not db.get(ExternalDisk, 1).verify_recommended


# --- C: retention -----------------------------------------------------------------------------------------------
def test_the_rules_are_the_ones_of_proxmox():
    """tests/fixtures/pve_prune.json: answers of `prune_mark_backup_group` itself
    (PVE/Storage.pm), run in Perl on these series."""
    cases = json.loads((Path(__file__).parent / "fixtures" / "pve_prune.json").read_text(encoding="utf-8"))["cases"]
    assert len(cases) > 50
    for case in cases:
        ours = direct_retention.mark(case["times"], case["options"], case["zone"])
        assert [rule is not None for rule in ours] == [bool(kept) for kept in case["keep"]], case


def test_the_oldest_backups_leave_after_a_good_one(web, host, vzd, session_factory):  # noqa: F811
    names = _history(session_factory, host, 3, 2, 1)
    _keep(web, 2)
    preview = web.post("/api/v1/disks/1/retention/preview", json={"retention": {"keep_last": 2}}).json()
    assert _last(web, verify_after_backup=True)["status"] == "success"
    assert set(host.pve.deleted()) == {name for group in names.values() for name in group[:2]}
    assert preview["deleted"] == 6 and preview["groups"][0] == {"group": "vm/100", "kept": 1, "deleted": 2}
    with session_factory() as db:
        assert {copy.file_name for copy in db.query(DirectCopy) if copy.removed_at} == set(host.pve.deleted())
    codes = _codes(session_factory)
    assert codes.count("retention_deleted") == 6 and "retention_result" in codes
    assert all(item["versions"] == 2 for item in web.get("/api/v1/disks/1/contents").json()["items"])


def test_a_checksum_file_leaves_with_its_backup(web, host, vzd):  # noqa: F811
    _keep(web, 1)
    for _ in range(2):
        _last(web, verify_after_backup=True)
    left = {name for name in host.files if name.endswith(".sha256")}
    assert len(left) == 3 and all(name.removesuffix(".sha256") in host.files for name in left)


def test_a_preview_changes_nothing(web, host, vzd, session_factory):  # noqa: F811
    _history(session_factory, host, 3, 2, 1)
    before = dict(host.files)

    def preview(**rules):
        return web.post("/api/v1/disks/1/retention/preview", json={"retention": rules}).json()

    assert preview(keep_last=1)["deleted"] == 9 and preview(keep_last=4) == {"deleted": 0, "groups": []}
    assert preview(keep_last=0)["detail"]["code"] == "retention_invalid"
    assert host.files == before and host.pve.deleted() == []


@pytest.mark.parametrize("today", ["copy_failed", "verify_failed", "read_error", "not_verified", "every_copy_failed"])
def test_nothing_leaves_without_a_good_copy_today(web, host, vzd, session_factory, today):  # noqa: F811
    names = _history(session_factory, host, 3, 2, 1)
    _keep(web, 1)
    verdicts = {"verify_failed": ("damaged", "archive_invalid"), "read_error": ("read_error", "read_error"), "not_verified": ("unverified", "tool_failed")}
    if today in verdicts:
        host.verdict["100"] = verdicts[today]
    else:
        vzd.plan = dict.fromkeys(names if today == "every_copy_failed" else ["vm/100"], "fail")
    _last(web, verify_after_backup=True)
    assert not set(names["vm/100"]) & set(host.pve.deleted()) and set(names["vm/100"]) <= set(host.files)
    assert bool(host.pve.deleted()) == (today != "every_copy_failed")


@pytest.mark.parametrize("change", ["pulled", "unmounted", "other_volume", "other_storage", "new_copy_gone"])
def test_the_disk_is_looked_at_again_just_before(web, host, vzd, session_factory, change):  # noqa: F811
    _history(session_factory, host, 3, 2, 1)
    _keep(web, 1)
    zone, state, read = direct_retention.host_zone, host.state, host.pve._read
    today = f"{datetime.now(PARIS):%Y_%m_%d}"

    def now(db):  # called once the retention starts
        if change == "pulled":
            host.present, host.mounted, host.dead = False, False, True
        elif change == "unmounted":
            host.mounted = False
        elif change == "other_volume":
            host.state = lambda payload: {**state(payload), "volume_found": False}
        elif change == "other_storage":
            host.state = lambda payload: {**state(payload), "storage_id": "pbo-another"}
        else:
            host.pve._read = lambda path: [item for item in read(path) if today not in item["volid"]] if "/content" in path else read(path)
        return zone(db)

    with patch("app.services.direct_retention.host_zone", now):
        run = _last(web)
    assert host.pve.deleted() == [] and "cleanup_failed" in _codes(session_factory)
    assert run["status"] == "success"  # a warning, never a failure


def test_protected_foreign_and_changed_files_are_left_alone(web, host, vzd, session_factory):  # noqa: F811
    names = _history(session_factory, host, 5, 4, 3, 2)
    _keep(web, 1)
    protected, changed = names["vm/100"][:2]
    foreign = "vzdump-qemu-100-2020_01_01-00_00_00.vma.zst"
    host.pve.protected = {protected}
    host.files |= {changed: host.files[changed] + 1, foreign: GIB}  # `changed`: no longer the file PBO wrote
    assert _last(web)["status"] == "success"
    assert {name for name in host.pve.deleted() if "-100-" in name} == set(names["vm/100"][2:])
    assert {protected, changed, foreign} <= set(host.files) and "cleanup_failed" in _codes(session_factory)


def test_a_backup_of_an_older_volume_of_the_disk_is_never_deleted(web, host, vzd, session_factory):  # noqa: F811
    names = _history(session_factory, host, 3, 2, partuuid="another-volume")
    _keep(web, 1)
    _last(web)
    assert host.pve.deleted() == [] and set(names["vm/100"]) <= set(host.files)


def test_an_error_of_the_retention_is_only_a_warning(web, host, vzd, session_factory):  # noqa: F811
    _history(session_factory, host, 3, 2, 1)
    _keep(web, 1)

    def refuse(volume):
        raise RuntimeError("HTTP 403: Permission check failed")

    host.pve._delete = refuse
    assert _last(web)["status"] == "success" and _codes(session_factory).count("cleanup_failed") == 9
    with session_factory() as db:
        assert not [copy for copy in db.query(DirectCopy) if copy.removed_at]


def test_two_backups_the_same_day_and_a_clock_change(host, web, vzd, session_factory):  # noqa: F811
    """25 October 2026, 03:00 → 02:00 in Paris: both 02:30 are the same day, and
    the same week as the backup of Monday the 19th."""
    first = int(datetime(2026, 10, 25, 0, 30, tzinfo=ZoneInfo("UTC")).timestamp())
    times = [first - 6 * DAY, first, first + 3600, first + 2 * 3600]
    assert direct_retention.mark(times, {"keep-daily": 2}, "Europe/Paris") == ["keep-daily", None, None, "keep-daily"]
    assert direct_retention.mark(times, {"keep-weekly": 2}, "Europe/Paris") == [None, None, None, "keep-weekly"]
    with session_factory() as db:
        # The hour that exists twice: the name alone cannot tell, the task can.
        for when in times[1:3]:
            _old(db, host, "vm/100", when)
        assert [item.when for item in direct_retention.backups_of(db, db.get(ExternalDisk, 1), "Europe/Paris")["vm/100"]] == times[1:3]


def test_the_log_of_a_failure_stays_until_the_next_good_backup(web, host, vzd):  # noqa: F811
    vzd.plan = {"vm/100": "fail", "ct/101": "fail"}
    _last(web)
    host.files["vzdump-qemu-100-2020_01_01-00_00_00.log"] = 1  # not PBO's
    assert len([name for name in host.files if name.endswith(".log")]) == 3
    vzd.plan = {}
    _last(web)
    assert [name for name in host.files if name.endswith(".log")] == ["vzdump-qemu-100-2020_01_01-00_00_00.log"]


def test_the_log_of_a_cancelled_copy_leaves_with_its_file(web, host, vzd, session_factory):  # noqa: F811
    vzd.at = {("ct/101", 2): lambda: web.post("/api/v1/external-backups/runs/1/cancel")}
    assert _last(web)["current_step"] == "cancelled"
    assert not [name for name in host.files if not name.endswith(".zst")] and "copy_log_removed" in _codes(session_factory)


def test_not_enough_room_never_deletes_anything(web, host, vzd, session_factory):  # noqa: F811
    _history(session_factory, host, 3, 2, 1, size=4 * GIB)
    _keep(web, 1)
    assert web.post("/api/v1/disks/1/contents/refresh").status_code == 200
    host.total = host.used + sum(host.files.values()) + GIB
    before = dict(host.files)
    assert _start(web).json()["detail"]["code"] == "insufficient_space" and host.files == before


def test_whatever_happens_each_machine_keeps_a_valid_backup(web, host, vzd, session_factory):  # noqa: F811
    """150 random histories, rules and incidents. Seeded: a failure can be replayed."""
    removed_total = 0
    with session_factory() as db:
        disk = db.get(ExternalDisk, 1)
        for seed in range(150):
            rng = random.Random(seed)
            now = int(time.time())
            db.query(DirectCopy).delete()
            db.query(ExternalBackupRun).delete()
            host.files.clear()
            host.pve.protected.clear()
            run = ExternalBackupRun(disk_id=1, status=BackupRunStatus.RUNNING, started_at=datetime.utcnow(), created_at=datetime.utcnow(), target_path="/mnt/pbo/x", datastore_name="x", mode=ExternalBackupMode.DEDICATED, verify_after_backup=rng.random() < 0.5)
            db.add(run)
            rules = {rule: rng.randint(0, 3) for rule in ("keep_last", "keep_weekly", "keep_monthly")}
            disk.retention = rules if any(rules.values()) else {"keep_last": 1}
            db.commit()
            valid: dict[str, set[str]] = {}
            foreign = "vzdump-qemu-100-2020_01_01-00_00_00.vma.zst"
            host.files[foreign] = GIB
            untouchable = {foreign}
            for guest in ("vm/100", "ct/101", "vm/102"):
                valid[guest] = set()
                for ago in sorted(rng.sample(range(60, 90 * 24 * 60), rng.randint(0, 8)), reverse=True):
                    damaged, there, protected, other = (rng.random() < chance for chance in (0.2, 0.85, 0.1, 0.1))
                    result = "damaged" if damaged else rng.choice([None, "ok", "unverified"])
                    copy = _old(db, host, guest, now - ago * 60, on_disk=there, verify_result=result, **({"partuuid": "another"} if other else {}))
                    if there and protected:
                        host.pve.protected.add(copy.file_name)
                    if there and (damaged or protected or other):
                        untouchable.add(copy.file_name)
                    if there and not damaged and not other:
                        valid[guest].add(copy.file_name)
                today = rng.choice(["done", "done", "done", "failed", "skipped", None])
                if today:
                    result = rng.choice(["ok", "ok", "damaged", "read_error", "unverified", None]) if today == "done" else None
                    there = today == "done" and rng.random() < 0.85
                    copy = _old(db, host, guest, now, on_disk=there, run_id=run.id, status=today, verify_result=result)
                    if there and result not in {"damaged", "read_error"}:
                        valid[guest].add(copy.file_name)
            direct_retention.apply(RunContext(db, run, disk, lambda **_: None))
            for guest, names in valid.items():
                assert not names or names & set(host.files), (seed, guest)
            assert untouchable <= set(host.files), seed
            for copy in db.query(DirectCopy).filter(DirectCopy.removed_at.is_not(None)):
                removed_total += 1
                fresh = db.query(DirectCopy).filter_by(run_id=run.id, guest=copy.guest).one()
                assert fresh.status == "done" and not fresh.is_damaged and fresh.file_name in host.files, seed
                assert fresh.verify_result == "ok" or not run.verify_after_backup, seed
    assert removed_total > 50  # the test did delete something
