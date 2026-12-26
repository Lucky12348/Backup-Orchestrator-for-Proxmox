"""Phase 8.5, BACKUP_MODE=direct: putting one machine back in Proxmox. Proxmox and
the host agent are simulated at the network (restore_fake.py says what each step
does in the sources)."""

from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
from restore_fake import GIB, Restores
from test_direct_backup import _codes, _get, _last, vzd  # noqa: F401 - fixture
from test_direct_mode import host, web  # noqa: F401 - fixtures
from test_direct_planning import planned, tick  # noqa: F401 - fixtures

from app.models import DirectCopy, ExternalBackupRun, ExternalDisk, GuestRestore, NotificationDelivery, ScheduledBackupRun
from app.services import direct_backup, direct_contents, direct_disks, guest_restores, run_control
from app.services.direct_restore import DiskSource
from app.services.external_backups import execute_external_backup_run
from app.services.setup_wizard import PVE_PRIVILEGES

VM = "local-lvm:vm-100-disk-0"


@pytest.fixture
def pve(web, host, vzd):  # noqa: F811
    """Three machines copied once and read back, all stopped. The backup of
    vm/102 and ct/103 is complete: they can be replaced."""
    host.pve.guests["qemu/102"] = {"name": "web", "scsi0": "local-lvm:vm-102-disk-0,size=2G", "net0": "virtio=AA:BB,bridge=vmbr0", "onboot": "1"}
    host.pve.guests["lxc/103"] = {"hostname": "files", "unprivileged": "1", "rootfs": "local-lvm:vm-103-disk-0,size=4G", "mp0": "local-lvm:vm-103-disk-1,mp=/data,backup=1,size=1G", "net0": "name=eth0,bridge=vmbr1,hwaddr=AA:CC"}
    host.pve.guests["lxc/101"] |= {"hostname": "media", "unprivileged": "1"}
    fake = Restores(host, vzd)
    assert _last(web, verify_after_backup=True)["status"] == "success"
    return fake


def _file(host, vmid) -> str:  # noqa: F811
    return next(name for name in sorted(host.files, reverse=True) if name.split("-")[2] == str(vmid) and name.endswith(".zst"))


def _preview(web, host, machine, /, **body):  # noqa: F811
    return web.post("/api/v1/restores/preview", json={"disk_id": 1, "copy": _file(host, machine), **body}).json()


def _start(web, host, machine, /, **body):  # noqa: F811
    return web.post("/api/v1/restores", json={"disk_id": 1, "copy": _file(host, machine), "confirmation": True, **body})


def _restore(web, host, machine, /, **body) -> dict:  # noqa: F811
    answer = _start(web, host, machine, **body)
    assert answer.status_code == 200, answer.json()
    return _get(web, answer.json()["run_id"])


def _refusal(web, host, machine, /, **body) -> str:  # noqa: F811
    answer = _start(web, host, machine, **body)
    assert answer.status_code == 409, answer.json()
    return answer.json()["detail"]["code"]


def _codes_of(answer) -> set[str]:
    return {item["code"] for item in answer["reasons"]}


REPLACE_VM = {"replace": True, "confirm_name": "web"}
REPLACE_CT = {"replace": True, "confirm_name": "files"}


# --- to a new number --------------------------------------------------------------------------------
def test_a_vm_goes_to_a_new_number(web, host, pve, session_factory):  # noqa: F811
    seen = _preview(web, host, 102)
    assert (seen["vmid"], seen["next_vmid"], seen["unique"], seen["replace"]) == ("104", "104", True, False)
    assert seen["original_storages"] == ["local-lvm"] and seen["original_available"] and seen["reasons"] == []
    assert [item["id"] for item in seen["storages"]] == ["local-lvm", "tank"]
    assert seen["targets"] == [{"id": "local-lvm", "needed_bytes": 2 * GIB, "free_bytes": 900 * GIB}]
    before = dict(pve.pve.guests["qemu/102"])

    run = _restore(web, host, 102)
    assert (run["status"], run["kind"]) == ("success", "restore")
    archive = f"pbo-wd123abcd:backup/{_file(host, 102)}"
    assert pve.asked == [("qemu", {"vmid": "104", "archive": archive, "unique": 1})]
    assert pve.pve.guests["qemu/104"]["net0"] == "virtio=NEW,bridge=vmbr0" and "qemu/104" not in pve.running
    assert pve.pve.guests["qemu/102"] == before
    restored = run["restoration"]
    assert (restored["status"], restored["target"], restored["outcome"], restored["url"]) == ("done", "vm/104", None, "https://pve:8006/#v1:0:=qemu%2F104")
    assert "It is not started." in run["message"]
    assert _codes(session_factory) == [
        "run_created_restore", "run_starting_restore", "direct_mounting", "direct_ready", "restore_already_verified",
        "restore_to_new", "restore_task_started", "restore_done", "direct_kept_mounted",
    ]  # fmt: skip
    assert host.mounted


def test_the_vm_shows_its_progress(web, host, pve, session_factory):  # noqa: F811
    seen = {}

    def look():
        seen.update(_get(web, 2)["restoration"], run=_get(web, 2)["progress_percent"])

    pve.at = {2: look}
    _restore(web, host, 102)
    assert (seen["percent"], seen["speed"], seen["run"]) == (50, "512.0 MiB/s", 50)


def test_a_container_with_a_folder_of_the_host(web, host, pve):  # noqa: F811
    seen = _preview(web, host, 101, vmid="555", storage="tank")
    assert {(item["volume"], item["reason"]) for item in seen["not_restored"]} == {("mp0", "bind_mount"), ("mp1", "no_backup")}
    assert _restore(web, host, 101, vmid="555", storage="tank")["status"] == "success"
    kind, data = pve.asked[0]
    # The folder is left out by naming the volumes: Proxmox refuses it for anyone but root.
    assert kind == "lxc" and data["restore"] == 1 and "storage" not in data and "mp0" not in data and "force" not in data
    assert data["rootfs"] == "tank:4" and data["mp1"] == "tank:100,mp=/data"
    assert set(pve.pve.guests["lxc/555"]) >= {"rootfs", "mp1"}


def test_a_simple_container_uses_one_storage(web, host, pve):  # noqa: F811
    _restore(web, host, 103)
    assert pve.asked[0][1] == {"vmid": "104", "ostemplate": f"pbo-wd123abcd:backup/{_file(host, 103)}", "restore": 1, "unique": 1, "storage": "local-lvm"}


def test_a_deleted_machine_comes_back_under_its_number(web, host, pve, session_factory):  # noqa: F811
    del pve.pve.guests["qemu/102"]
    copies = web.get("/api/v1/restores/copies", params={"guest": "vm/102"}).json()
    assert len(copies) == 1 and copies[0]["verified"] == "ok"
    seen = _preview(web, host, 102, vmid="102")
    assert (seen["original"], seen["unique"], seen["reasons"]) == (None, False, [])
    assert _restore(web, host, 102, vmid="102")["status"] == "success"
    assert pve.pve.guests["qemu/102"]["net0"].startswith("virtio=AA:BB") and "unique" not in pve.asked[0][1]
    # The same backup again: that machine kept its MAC addresses.
    assert _preview(web, host, 102)["unique"] is True


def test_a_second_restore_never_shares_the_mac_of_the_first(web, host, pve):  # noqa: F811
    del pve.pve.guests["qemu/102"]
    _restore(web, host, 102, vmid="700")
    assert _preview(web, host, 102)["unique"] is True


def test_warnings_before_a_restore(web, host, pve):  # noqa: F811
    pve.running.add("qemu/102")
    pve.stores["local-lvm"]["avail"] = GIB
    host.files[_file(host, 102)] = GIB // 2
    with patch("app.services.direct_restore._on_disk", _smaller):
        seen = _preview(web, host, 102)
    assert seen["original"]["running"] and seen["onboot"]
    assert {item["code"] for item in seen["warnings"]} == {"original_running", "starts_at_boot", "space_may_be_short"} and not seen["reasons"]


def _smaller(db, disk):
    return [
        {"copy": copy.file_name, "guest": copy.guest, "name": None, "at": None, "size_bytes": 1, "foreign": False, "verified": "ok", "verified_at": None}
        for copy in direct_contents.own_copies(db, disk)
    ]


@pytest.mark.parametrize(
    ("change", "body", "code"),
    [
        (lambda pve: None, {"vmid": "100"}, "vmid_used"),
        (lambda pve: pve.elsewhere.update({"900": {"vmid": 900, "type": "qemu", "node": "pve2", "status": "stopped"}}), {"vmid": "900"}, "vmid_used"),
        (lambda pve: None, {"storage": "pbo-wd123abcd"}, "storage_of_pbo"),
        (lambda pve: None, {"storage": "nowhere"}, "storage_unusable"),
        (lambda pve: pve.stores.pop("local-lvm"), {}, "storage_needed"),
        (lambda pve: pve.stores["tank"].update(avail=1), {"storage": "tank"}, "space_short"),
        (lambda pve: pve.privileges.discard("SDN.Use"), {}, "pve_permission_missing"),
        (lambda pve: pve.privileges.discard("VM.Allocate"), {}, "pve_permission_missing"),
        (lambda pve: pve.privileges.discard("Datastore.AllocateSpace"), {}, "pve_permission_missing"),
        (lambda pve: pve.saved["qemu/102"].update(usb0="host=1-2"), {}, "needs_root"),
        (lambda pve: pve.saved["qemu/102"].update(hostpci0="mapping=gpu"), {}, "needs_root"),
        (lambda pve: setattr(pve, "archives", {_file(pve.host, 102): "nothing useful"}), {}, "config_unreadable"),
    ],
)
def test_refusals_of_a_new_number(web, host, pve, change, body, code):  # noqa: F811
    change(pve)
    assert code in _codes_of(_preview(web, host, 102, **body))
    assert _refusal(web, host, 102, **body) == code
    assert not pve.asked and web.get("/api/v1/external-backups/runs").json()[0]["id"] == 1  # no run created


def test_a_missing_right_comes_with_its_command(web, host, pve):  # noqa: F811
    pve.privileges -= {"SDN.Use", "VM.Allocate"}
    reason = _preview(web, host, 102)["reasons"][0]
    assert reason["privileges"] == "SDN.Use, VM.Allocate"
    assert reason["command"] == f'pveum role modify PBO --privs "{",".join(PVE_PRIVILEGES)}"' and "token" not in reason["command"]
    # Naming the volumes of a container needs one more; a plain one does not.
    pve.privileges = {"VM.Allocate", "SDN.Use", "Datastore.AllocateSpace", "Datastore.Allocate"}
    assert _preview(web, host, 101)["reasons"][0]["privileges"] == "VM.Config.Disk"
    assert _preview(web, host, 103)["reasons"] == []
    pve.saved["lxc/103"].pop("unprivileged")
    assert _preview(web, host, 103)["reasons"][0]["privileges"] == "Sys.Modify"


def test_a_device_of_the_host_shows_the_root_command(web, host, pve):  # noqa: F811
    pve.saved["qemu/102"]["usb0"] = "host=1-2"
    pve.saved["qemu/102"]["usb1"] = "spice"
    reason = _preview(web, host, 102, storage="tank")["reasons"][0]
    assert reason["devices"] == "usb0"
    assert reason["command"] == f"qmrestore pbo-wd123abcd:backup/{_file(host, 102)} 104 --storage tank --unique 1"


# --- over the existing machine --------------------------------------------------------------------------
@pytest.mark.parametrize(("vmid", "body"), [(102, REPLACE_VM), (103, REPLACE_CT)])
def test_replace_a_machine(web, host, pve, session_factory, vmid, body):  # noqa: F811
    seen = _preview(web, host, vmid, replace=True)
    assert seen["current_name"] == body["confirm_name"] and seen["reasons"] == [] and not seen["unique"]
    reads = len(host.checks)
    run = _restore(web, host, vmid, **body)
    assert run["status"] == "success", run["message"]
    assert len(host.checks) == reads + 1  # read back by this very run
    assert pve.asked[0][1]["force"] == 1 and "unique" not in pve.asked[0][1]
    codes = _codes(session_factory)
    assert codes.index("read_back_ok") < codes.index("restore_to_replace") < codes.index("restore_task_started")
    # Another time, from the same backup, although the volumes have new names.
    assert _restore(web, host, vmid, **body)["status"] == "success"


def test_the_volumes_of_a_replaced_container_are_followed(web, host, pve):  # noqa: F811
    _restore(web, host, 103, **REPLACE_CT)
    assert "disk-2" in pve.pve.guests["lxc/103"]["rootfs"]  # the new ones were made before the old ones went
    pve.pve.guests["lxc/103"]["mp0"] = "local-lvm:vm-103-disk-9,mp=/data,backup=1,size=1G"  # another volume since
    assert _refusal(web, host, 103, **REPLACE_CT) == "volumes_missing"


def _change(kind, **values):
    return lambda pve: pve.pve.guests[kind].update(values)


@pytest.mark.parametrize(
    ("change", "body", "code"),
    [
        (lambda pve: None, {"confirm_name": "Web"}, "name_mismatch"),
        (lambda pve: None, {"confirm_name": None}, "name_mismatch"),
        (lambda pve: None, {"vmid": "100"}, "replace_other_number"),
        (lambda pve: pve.running.add("qemu/102"), {}, "machine_running"),
        (_change("qemu/102", lock="backup"), {}, "machine_locked"),
        (_change("qemu/102", protection="1"), {}, "machine_protected"),
        (_change("qemu/102", template="1"), {}, "machine_template"),
        (lambda pve: pve.ha.add("qemu/102"), {}, "machine_in_ha"),
        (lambda pve: pve.snapshots.update({"qemu/102": {"before": {"scsi0": "local-lvm:vm-102-disk-0,size=2G"}}}), {}, "snapshots_not_announced"),
        (lambda pve: pve.stores["local-lvm"].update(avail=GIB), {}, "space_short"),
        (_change("qemu/102", scsi1="tank:vm-102-disk-5,size=1G"), {}, "volumes_missing"),
        (_change("qemu/102", scsi0="tank:vm-102-disk-0,size=2G"), {}, "volumes_missing"),
        (_change("qemu/102", scsi0="local-lvm:vm-102-disk-0,size=2G,backup=0"), {}, "volumes_missing"),
        (_change("qemu/102", scsi1="/dev/disk/by-id/x"), {}, "volumes_missing"),
        (_change("qemu/102", unused0="local-lvm:vm-102-disk-7"), {}, "volumes_missing"),
        (_change("qemu/102", efidisk0="local-lvm:vm-102-disk-8,size=4M"), {}, "volumes_missing"),
        (lambda pve: pve.pve.guests.pop("qemu/102"), {}, "replace_no_machine"),
        (lambda pve: (pve.pve.guests.pop("qemu/102"), pve.pve.guests.update({"lxc/102": {"hostname": "web"}})), {}, "replace_other_machine"),
        (lambda pve: (pve.pve.guests.pop("qemu/102"), pve.elsewhere.update({"102": {"vmid": 102, "type": "qemu", "node": "pve2"}})), {}, "replace_other_machine"),
    ],
)
def test_refusals_of_a_replacement(web, host, pve, change, body, code):  # noqa: F811
    change(pve)
    before = {name: dict(config) for name, config in pve.pve.guests.items()}
    assert _refusal(web, host, 102, **{**REPLACE_VM, **body}) == code
    assert not pve.asked and pve.pve.guests == before


@pytest.mark.parametrize(
    "values",
    [
        {"mp1": "/tank/media,mp=/media"},
        {"mp1": "/dev/sdx,mp=/media"},
        {"mp1": "local-lvm:vm-103-disk-4,mp=/more,backup=1,size=1G"},
        {"mp0": "local-lvm:vm-103-disk-1,mp=/data,size=1G"},
        {"lxc": [["lxc.mount.entry", "/tank/x mnt/x none bind"]]},
        {"lxc": [["lxc.idmap", "u 0 100000 65536"]]},
        {"unused0": "local-lvm:vm-103-disk-6"},
    ],
)
def test_a_container_is_never_replaced_when_something_would_be_lost(web, host, pve, values):  # noqa: F811
    pve.pve.guests["lxc/103"].update(values)
    seen = _preview(web, host, 103, replace=True)
    assert _codes_of(seen) == {"volumes_missing"} and seen["missing"]
    assert _refusal(web, host, 103, **REPLACE_CT) == "volumes_missing" and not pve.asked


def test_announced_snapshots_are_accepted_but_not_their_unknown_volumes(web, host, pve):  # noqa: F811
    pve.snapshots["qemu/102"] = {"before": {"scsi0": "local-lvm:vm-102-disk-0,size=2G"}}
    assert _preview(web, host, 102, replace=True)["snapshots"] == ["before"]
    pve.snapshots["qemu/102"]["before"]["scsi3"] = "local-lvm:vm-102-disk-9,size=2G"
    assert _refusal(web, host, 102, **REPLACE_VM, snapshots=["before"]) == "volumes_missing"
    del pve.snapshots["qemu/102"]["before"]["scsi3"]
    assert _restore(web, host, 102, **REPLACE_VM, snapshots=["before"])["status"] == "success"


@pytest.mark.parametrize("change", [lambda pve: pve.running.add("qemu/102"), _change("qemu/102", scsi1="tank:vm-102-disk-5,size=1G"), _change("qemu/102", name="other")])
def test_the_machine_changed_while_the_backup_was_read(web, host, pve, change, session_factory):  # noqa: F811
    host.before_check = lambda name: change(pve)
    run = _restore(web, host, 102, **REPLACE_VM)
    assert (run["status"], run["current_step"]) == ("failed", "restore_refused") and not pve.asked
    assert _codes(session_factory)[-1] == "restore_refused"
    assert pve.pve.guests["qemu/102"]["scsi0"].startswith("local-lvm:vm-102-disk-0")


# --- the backup itself --------------------------------------------------------------------------------------
def test_a_damaged_backup_is_refused(web, host, pve, session_factory):  # noqa: F811
    with session_factory() as db:
        db.query(DirectCopy).filter_by(guest="vm/102").one().verify_result = "damaged"
        db.commit()
    assert _refusal(web, host, 102) == "copy_damaged" and _refusal(web, host, 102, **REPLACE_VM) == "copy_damaged"


@pytest.mark.parametrize(("verdict", "step"), [(("damaged", "archive_invalid"), "restore_copy_damaged"), (("read_error", "io"), "restore_copy_damaged"), (("unverified", "tool_missing"), "restore_copy_unverified")])
def test_a_backup_never_verified_is_read_first(web, host, pve, session_factory, verdict, step):  # noqa: F811
    with session_factory() as db:
        copy = db.query(DirectCopy).filter_by(guest="vm/102").one()
        copy.verify_result = copy.sha256 = copy.verified_at = None
        db.commit()
    host.verdict = {"102": verdict}
    run = _restore(web, host, 102)
    assert (run["status"], run["current_step"]) == ("failed", step) and not pve.asked
    host.verdict = {}
    if verdict[0] == "unverified":
        assert _restore(web, host, 102)["status"] == "success"
    else:
        assert _refusal(web, host, 102) == "copy_damaged"  # known from now on


def test_after_a_removal_without_eject_the_backup_is_read_again(web, host, pve, session_factory):  # noqa: F811
    with session_factory() as db:
        db.get(ExternalDisk, 1).verify_recommended = True
        db.commit()
    _restore(web, host, 102)
    assert "read_back_ok" in _codes(session_factory)


def test_a_backup_not_made_by_pbo(web, host, pve, session_factory):  # noqa: F811
    name = "vzdump-qemu-102-2020_01_02-03_04_05.vma.zst"
    host.files[name] = GIB
    web.post("/api/v1/disks/1/contents/refresh")
    foreign = next(item for item in web.get("/api/v1/restores/copies", params={"disk_id": 1}).json() if item["copy"] == name)
    assert foreign["foreign"] and foreign["guest"] == "vm/102" and foreign["size_bytes"] == GIB
    body = {"disk_id": 1, "copy": name, "confirmation": True}
    assert web.post("/api/v1/restores", json={**body, **REPLACE_VM}).json()["detail"]["code"] == "replace_foreign"
    reads = len(host.checks)
    run = _get(web, web.post("/api/v1/restores", json=body).json()["run_id"])
    assert run["status"] == "success" and len(host.checks) == reads + 1
    host.verdict = {name: ("damaged", "archive_invalid")}
    run = _get(web, web.post("/api/v1/restores", json=body).json()["run_id"])
    assert run["current_step"] == "restore_copy_damaged"


def test_an_unknown_backup(web, host, pve):  # noqa: F811
    answer = web.post("/api/v1/restores", json={"disk_id": 1, "copy": "vzdump-qemu-102-2020_01_02-03_04_05.vma.zst", "confirmation": True})
    assert answer.json()["detail"]["code"] == "copy_missing"
    name = _file(host, 102)
    del host.files[name]  # deleted in Proxmox since
    assert web.post("/api/v1/restores", json={"disk_id": 1, "copy": name, "confirmation": True}).json()["detail"]["code"] == "copy_missing"


# --- the disk ---------------------------------------------------------------------------------------------------
def test_the_run_mounts_the_disk_and_ejects_it_on_request(web, host, pve, session_factory):  # noqa: F811
    host.mounted = False
    with session_factory() as db:
        direct_disks.reconcile(db)
    name = _file(host, 102)
    seen = web.post("/api/v1/restores/preview", json={"disk_id": 1, "copy": name}).json()
    assert seen["needs_mount"] and seen["reasons"] == []
    run = _get(web, web.post("/api/v1/restores", json={"disk_id": 1, "copy": name, "confirmation": True, "auto_eject_after_success": True}).json()["run_id"])
    assert run["status"] == "success" and not host.mounted
    assert "auto_ejected" in _codes(session_factory)


def test_copies_are_listed_while_the_disk_is_unplugged(web, host, pve, session_factory):  # noqa: F811
    with session_factory() as db:
        disk = db.get(ExternalDisk, 1)
        disk.connected, disk.direct.mounted = False, False
        db.commit()
    copies = web.get("/api/v1/restores/copies").json()
    assert {item["guest"] for item in copies} == {"vm/100", "ct/101", "vm/102", "ct/103"} and not any(item["connected"] for item in copies)
    assert _refusal(web, host, 102) == "disk_not_connected"


def test_one_operation_at_a_time(web, host, pve, session_factory):  # noqa: F811
    refused = {}

    def try_everything():
        for name, path, body in (
            ("backup", "/api/v1/external-backups/run", {"disk_id": 1, "confirmation": True}),
            ("restore", "/api/v1/restores", {"disk_id": 1, "copy": _file(host, 102), "confirmation": True}),
            ("verify", "/api/v1/disks/1/verify", {"confirmation": True}),
            ("eject", "/api/v1/disks/1/eject", {}),
            ("format", "/api/v1/disks/1/direct/prepare", {"encrypt": False}),
        ):
            refused[name] = web.post(path, json=body).status_code
        refused["copy"] = web.delete("/api/v1/disks/1/copies/3").status_code

    pve.at = {1: try_everything}
    assert _restore(web, host, 102)["status"] == "success"
    assert set(refused.values()) == {409} and len(refused) == 6


# --- failures and what is left -------------------------------------------------------------------------------------
RELEASES = pytest.mark.parametrize("release", ["9.2.15", "9.2.16"])


def _settle(session_factory, late=None):  # noqa: F811
    with session_factory() as db:
        if late is not None:
            db.query(GuestRestore).one().finished_at = datetime.utcnow() - late
            db.commit()
        guest_restores.settle_leftovers(db)


@RELEASES
@pytest.mark.parametrize("vmid", [102, 103])
@pytest.mark.parametrize("plan", ["early", "fail"])
def test_a_failed_restore_leaves_nothing(web, host, pve, session_factory, release, vmid, plan):  # noqa: F811
    before, volumes = dict(pve.pve.guests), set(pve.volumes)
    pve.plan, pve.release = plan, release
    run = _restore(web, host, vmid)
    assert (run["status"], run["current_step"]) == ("failed", "restore_failed") and (plan == "early" or "zstd" in run["message"])
    left = run["restoration"]
    assert (left["outcome"], left["commands"], left["clean_pending"]) == ("removed", [], False)
    assert pve.pve.guests == before and pve.volumes == volumes
    assert pve.deleted == (["qemu/104"] if release == "9.2.15" and vmid == 102 else [])
    codes = _codes(session_factory)
    assert codes[-2:] == ["restore_nothing_left", "restore_failed"]
    with session_factory() as db:
        assert db.query(NotificationDelivery).count() == 0  # no channel: never an error


@pytest.mark.parametrize("plan", ["stuck", "killed"])
def test_the_volumes_go_one_by_one_then_the_empty_vm(web, host, pve, plan):  # noqa: F811
    """Bench 20: the configuration without a lock, and a volume it does not name."""
    before, volumes = dict(pve.pve.guests), set(pve.volumes)
    pve.plan = plan
    left = _restore(web, host, 102, vmid="800")["restoration"]
    assert (left["outcome"], left["commands"]) == ("removed", [])
    assert pve.freed == ["local-lvm:vm-800-disk-0"] and pve.deleted == ["qemu/800"]
    assert pve.pve.guests == before and pve.volumes == volumes


def test_older_disks_of_this_number_survive(web, host, pve):  # noqa: F811
    """One on the target storage, one on a storage the photograph does not cover."""
    orphans = {"local-lvm:vm-800-disk-0", "tank:vm-800-disk-0"}
    pve.volumes |= orphans
    pve.plan = "killed"
    left = _restore(web, host, 102, vmid="800")["restoration"]
    assert left["outcome"] == "removed" and pve.freed == ["local-lvm:vm-800-disk-1"]
    assert orphans <= pve.volumes and "qemu/800" not in pve.pve.guests


@pytest.mark.parametrize(("vmid", "release", "program"), [(102, "9.2.16", "qm"), (103, "9.2.15", "pct"), (103, "9.2.16", "pct")])
def test_a_lock_is_left_to_the_operator(web, host, pve, vmid, release, program):  # noqa: F811
    pve.volumes.add("local-lvm:vm-800-disk-0")
    pve.plan, pve.release = "killed", release
    left = _restore(web, host, vmid, vmid="800")["restoration"]
    made = ["local-lvm:vm-800-disk-1", *(["local-lvm:vm-800-disk-2"] if vmid == 103 else [])]
    assert left["outcome"] == "left" and not left["clean_pending"]
    assert left["commands"] == [f"{program} unlock 800", *(f"pvesm free {name}" for name in made), f"{program} destroy 800"]
    assert not pve.deleted and not pve.freed  # nothing is unlocked nor removed by PBO


def test_a_busy_volume_is_tried_again(web, host, pve, session_factory):  # noqa: F811
    pve.plan, pve.busy = "stuck", 2
    left = _restore(web, host, 102, vmid="800")["restoration"]
    assert (left["outcome"], left["clean_pending"]) == ("left", True)
    assert left["commands"] == ["pvesm free local-lvm:vm-800-disk-0", "qm destroy 800"]
    assert "restore_try_again" in _codes(session_factory) and not pve.deleted
    _settle(session_factory)
    assert _get(web, 2)["restoration"]["clean_pending"]
    _settle(session_factory)
    left = _get(web, 2)["restoration"]
    assert (left["outcome"], left["commands"], left["clean_pending"]) == ("removed", [], False) and pve.deleted == ["qemu/800"]


def test_pbo_does_not_try_for_ever(web, host, pve, session_factory):  # noqa: F811
    pve.plan, pve.busy = "stuck", 99
    _restore(web, host, 102, vmid="800")
    _settle(session_factory, late=timedelta(hours=2))
    left = _get(web, 2)["restoration"]
    assert (left["outcome"], left["clean_pending"]) == ("left", False) and left["commands"]


@pytest.mark.parametrize("over", [False, True])
def test_pbo_restarts_in_the_middle_of_the_cleanup(web, host, pve, session_factory, over):  # noqa: F811
    before = dict(pve.pve.guests)
    pve.plan = "stuck"

    class Stopped(BaseException):
        pass

    def stop(name):
        raise Stopped

    pve._destroy, destroy = stop, pve._destroy  # the volume is gone, not the configuration
    with pytest.raises(Stopped):
        _start(web, host, 102, vmid="800")
    pve._destroy = destroy
    assert pve.freed and "qemu/800" in pve.pve.guests
    if over:  # by the watch, once the run is over
        with session_factory() as db:
            db.get(ExternalBackupRun, 2).status = "FAILED"
            db.commit()
        _settle(session_factory, late=timedelta(hours=5))
    else:
        assert direct_backup.resume_runs(session_factory) == [2]
        assert _get(web, 2)["current_step"] == "restore_failed"
    left = _get(web, 2)["restoration"]
    assert (left["outcome"], left["clean_pending"]) == ("removed", False) and pve.pve.guests == before and len(pve.asked) == 1


def _someone_made_it(pve):
    pve.pve.tasks["UPID:pve1:0000AAAA:0000ABCD:7FFFFFFF:qmcreate:800:root@pam:"] = {"vmid": "800", "kind": "qmcreate", "status": "stopped", "exitstatus": "OK", "log": []}


@pytest.mark.parametrize(
    "change",
    [
        _someone_made_it,
        lambda pve: pve.running.add("qemu/800"),
        lambda pve: pve.snapshots.update({"qemu/800": {"mine": {}}}),
        lambda pve: pve.pve.guests["qemu/800"].update(name="mine"),
        lambda pve: pve.pve.guests["qemu/800"].update(memory="2048"),
        lambda pve: pve.pve.guests["qemu/800"].update(scsi1="tank:vm-800-disk-7,size=1G"),
        lambda pve: pve.pve.guests["qemu/800"].update(lock="backup"),
    ],
)
def test_a_machine_that_may_not_be_ours_is_left_alone(web, host, pve, change):  # noqa: F811
    pve.plan = "stuck"
    fail = pve._fail
    pve._fail = lambda task, why: (fail(task, why), change(pve))
    left = _restore(web, host, 102, vmid="800")["restoration"]
    assert (left["outcome"], left["commands"], left["clean_pending"]) == ("unsure", [], False)
    assert not pve.deleted and not pve.freed and "qemu/800" in pve.pve.guests


def test_it_changed_between_two_deletions(web, host, pve):  # noqa: F811
    pve.plan = "stuck"
    free = pve._free
    pve._free = lambda name: (free(name), pve.pve.guests["qemu/800"].update(name="mine"))[0]
    left = _restore(web, host, 102, vmid="800")["restoration"]
    assert left["outcome"] == "unsure" and not pve.deleted


@pytest.mark.parametrize(("vmid", "body"), [(102, REPLACE_VM), (103, REPLACE_CT)])
def test_a_replacement_that_fails_early_changes_nothing(web, host, pve, vmid, body):  # noqa: F811
    before, volumes = {name: dict(config) for name, config in pve.pve.guests.items()}, set(pve.volumes)
    pve.plan = "early"
    run = _restore(web, host, vmid, **body)
    assert run["restoration"]["outcome"] == "intact" and pve.pve.guests == before and pve.volumes == volumes


@pytest.mark.parametrize(("vmid", "body"), [(102, REPLACE_VM), (103, REPLACE_CT)])
def test_a_replacement_that_fails_late_says_the_machine_is_lost(web, host, pve, session_factory, vmid, body):  # noqa: F811
    pve.plan = "fail"
    run = _restore(web, host, vmid, **body)
    assert run["current_step"] == "restore_machine_lost" and "no longer usable" in run["message"]
    assert run["restoration"]["outcome"] == "lost" and "restore_machine_lost" in _codes(session_factory)
    # Restored again from the same backup: over what is left of it, or to its free number.
    pve.plan = None
    again = {**body, "replace": f"{'qemu' if vmid == 102 else 'lxc'}/{vmid}" in pve.pve.guests, "vmid": str(vmid)}
    assert _preview(web, host, vmid, replace=again["replace"], vmid=str(vmid))["reasons"] == []
    assert _restore(web, host, vmid, **again)["status"] == "success"


def test_a_machine_left_locked_shows_its_command(web, host, pve):  # noqa: F811
    pve.plan = "early"

    def lock():
        pve._fail = lambda task, why: task.update(status="stopped", exitstatus=why)  # killed before it could tidy up

    pve.at = {0: lock}
    left = _restore(web, host, 102, **REPLACE_VM)["restoration"]
    assert (left["outcome"], left["commands"]) == ("locked", ["qm unlock 102"])


def test_proxmox_refuses_the_request(web, host, pve):  # noqa: F811
    pve.refuse = RuntimeError("HTTP 500: unable to restore VM 104 - storage 'x' is not online")
    run = _restore(web, host, 102)
    assert run["current_step"] == "restore_failed" and "not online" in run["message"] and run["restoration"]["status"] == "failed"


@pytest.mark.parametrize("when", ["before the start", "before the last look", "during the request"])
def test_the_number_is_taken_since_the_preview(web, host, pve, when):  # noqa: F811
    """Bench 23: whenever it happens, the other machine is not touched."""
    other = {"name": "mine", "memory": "128", "scsi0": "tank:vm-800-disk-0,size=1G"}

    def take(*args):
        pve.pve.guests["qemu/800"] = dict(other)
        pve.volumes.add("tank:vm-800-disk-0")

    assert _preview(web, host, 102, vmid="800")["reasons"] == []
    if when == "before the start":
        take()
        assert _refusal(web, host, 102, vmid="800") == "vmid_used"
    elif when == "before the last look":
        verify = DiskSource.verify
        with patch.object(DiskSource, "verify", lambda self, ctx, row: (verify(self, ctx, row), take())):
            run = _restore(web, host, 102, vmid="800")
        assert (run["current_step"], run["restoration"]["code"]) == ("restore_refused", "vmid_used")
    else:
        photograph = guest_restores._photograph
        pve.refuse = RuntimeError("HTTP 500: unable to restore VM 800 - VM 800 already exists on node 'pve1'")
        with patch.object(guest_restores, "_photograph", lambda *args: (photograph(*args), take())[0]):
            run = _restore(web, host, 102, vmid="800")
        assert run["current_step"] == "restore_failed" and "already exists" in run["message"]
    assert pve.pve.guests["qemu/800"] == other and "tank:vm-800-disk-0" in pve.volumes
    assert not pve.deleted and not pve.freed and len(pve.asked) == (when == "during the request")


# --- cancelled, pulled out, restarted ---------------------------------------------------------------------------------
@RELEASES
@pytest.mark.parametrize("vmid", [102, 103])
def test_cancelled_during_the_restore(web, host, pve, session_factory, release, vmid):  # noqa: F811
    before, pve.release = dict(pve.pve.guests), release
    pve.at = {1: lambda: run_control.request(2)}
    run = _restore(web, host, vmid)
    assert (run["status"], run["current_step"], run["restoration"]["status"], run["restoration"]["outcome"]) == ("failed", "cancelled", "cancelled", "removed")
    assert pve.pve.guests == before and host.mounted
    assert "restore_nothing_left" in _codes(session_factory)


def test_cancelled_while_the_task_was_ending(web, host, pve):  # noqa: F811
    before = dict(pve.pve.guests)
    pve.at = {2: lambda: run_control.request(2)}
    run = _restore(web, host, 102)
    assert run["current_step"] == "cancelled" and run["restoration"]["outcome"] == "removed"
    assert pve.deleted == ["qemu/104"] and pve.pve.guests == before


def test_a_finished_replacement_is_never_deleted(web, host, pve):  # noqa: F811
    pve.at = {2: lambda: run_control.request(2)}
    run = _restore(web, host, 102, **REPLACE_VM)
    assert run["restoration"]["status"] == "done" and not pve.deleted and "scsi0" in pve.pve.guests["qemu/102"]


def test_cancelled_before_the_task(web, host, pve):  # noqa: F811
    host.before_check = lambda name: run_control.request(2)
    run = _restore(web, host, 102, **REPLACE_VM)
    assert run["current_step"] == "cancelled" and not pve.asked and run["restoration"]["status"] == "cancelled"


def test_the_disk_is_pulled_out(web, host, pve, session_factory):  # noqa: F811
    before = dict(pve.pve.guests)

    def pull():
        host.present, host.mounted, host.dead = False, False, True

    pve.at = {1: pull}
    run = _restore(web, host, 102)
    assert (run["status"], run["interrupted"], run["restoration"]["status"]) == ("failed", "during_restore", "interrupted")
    assert run["restoration"]["outcome"] == "removed" and pve.pve.guests == before
    codes = _codes(session_factory)
    assert "disk_pulled_during_restore" in codes and "restore_nothing_left" in codes


# --- it all happens at once: the task fails while the disk leaves, PBO is cancelled, Proxmox is silent ------------------
def _pull(host):  # noqa: F811
    host.present, host.mounted, host.dead = False, False, True


@RELEASES
@pytest.mark.parametrize(("vmid", "body"), [(102, {}), (103, {}), (102, REPLACE_VM), (103, REPLACE_CT)])
@pytest.mark.parametrize(("plan", "frame"), [("early", 0), ("fail", 1)])
def test_the_task_fails_as_the_disk_is_pulled_out(web, host, pve, session_factory, release, vmid, body, plan, frame):  # noqa: F811
    """Bench 18: `qmrestore` ends by itself before PBO sees that the disk left."""
    before, volumes = {name: dict(config) for name, config in pve.pve.guests.items()}, set(pve.volumes)
    pve.release, pve.plan, pve.at = release, plan, {frame: lambda: _pull(host)}
    run = _restore(web, host, vmid, **body)
    left = run["restoration"]
    assert (run["status"], run["interrupted"], left["status"], left["clean_pending"]) == ("failed", "during_restore", "interrupted", False)
    expected = ("removed", "restore_nothing_left") if not body else ("intact", "restore_intact") if plan == "early" else ("lost", "restore_machine_lost")
    codes = _codes(session_factory)
    assert left["outcome"] == expected[0] and "disk_pulled_during_restore" in codes and codes.count(expected[1]) == 1
    if left["outcome"] != "lost":
        assert pve.pve.guests == before and pve.volumes == volumes
    assert len(pve.deleted) <= 1


@pytest.mark.parametrize(("vmid", "body"), [(102, {}), (103, {}), (102, REPLACE_VM), (103, REPLACE_CT)])
def test_the_task_fails_as_the_run_is_cancelled(web, host, pve, session_factory, vmid, body):  # noqa: F811
    pve.plan, pve.at = "early", {0: lambda: run_control.request(2)}
    run = _restore(web, host, vmid, **body)
    left = run["restoration"]
    assert (run["current_step"], left["status"], left["outcome"]) == ("cancelled", "cancelled", "intact" if body else "removed")
    assert _codes(session_factory).count("restore_intact" if body else "restore_nothing_left") == 1


@pytest.mark.parametrize("pulled", [False, True])
@pytest.mark.parametrize("body", [{}, REPLACE_VM])
def test_proxmox_is_silent_while_the_restore_is_concluded(web, host, pve, session_factory, monkeypatch, body, pulled):  # noqa: F811
    before = {name: dict(config) for name, config in pve.pve.guests.items()}
    pve.plan = "early"
    restarted = direct_backup._host_restarted

    def silent(row):
        host.pve.down = True
        return restarted(row)

    monkeypatch.setattr(direct_backup, "_host_restarted", silent)
    if pulled:
        pve.at = {0: lambda: _pull(host)}
    left = _restore(web, host, 102, **body)["restoration"]
    assert (left["status"], left["clean_pending"], left["outcome"]) == ("interrupted" if pulled else "failed", True, None)
    assert _codes(session_factory).count("restore_outcome_unknown") == 1
    host.pve.down = False
    _settle(session_factory)
    left = _get(web, 2)["restoration"]
    assert (left["clean_pending"], left["outcome"]) == (False, "intact" if body else "removed") and pve.pve.guests == before


def test_an_unexpected_error_never_leaves_a_restore_running(web, host, pve, session_factory, monkeypatch):  # noqa: F811
    before = dict(pve.pve.guests)
    monkeypatch.setattr(guest_restores, "_read_line", lambda *args, **kwargs: (_ for _ in ()).throw(ValueError("unexpected")))
    left = _restore(web, host, 102)["restoration"]
    assert (left["status"], left["clean_pending"]) == ("failed", True)
    for _ in range(2):  # stops the task, then says what is left
        _settle(session_factory)
    left = _get(web, 2)["restoration"]
    assert (left["outcome"], left["clean_pending"]) == ("removed", False) and pve.pve.guests == before


def _orphan(web, host, pve, session_factory, *, machine=102, plan="killed", upid=True, run="over", **body):  # noqa: F811
    """What the former defect left in the database: the run is over, not its restore."""

    class Stopped(BaseException):
        pass

    pve.plan, ends = plan, guest_restores._stop
    guest_restores._stop, pve.at = (lambda *args: (_ for _ in ()).throw(Stopped())), {1: lambda: run_control.request(2)}
    try:
        with pytest.raises(Stopped):
            _start(web, host, machine, **body)
    finally:
        guest_restores._stop = ends
    with session_factory() as db:
        row = db.query(GuestRestore).one()
        assert row.status == "running" and not row.clean_pending
        if not upid:
            row.upid = None
        if run == "deleted":
            row.run_id = None
        if run != "active":
            found = db.get(ExternalBackupRun, 2)
            found.status, found.interrupted, found.finished_at = "FAILED", "during_restore", datetime.utcnow()
        db.commit()


def _row(session_factory):  # noqa: F811
    with session_factory() as db:
        return db.query(GuestRestore).one()


@pytest.mark.parametrize("run", ["over", "deleted"])
@pytest.mark.parametrize("upid", [True, False])
@pytest.mark.parametrize(("machine", "body"), [(102, {}), (103, {}), (102, REPLACE_VM)])
def test_a_forgotten_restore_is_taken_over_by_the_watch(web, host, pve, session_factory, run, upid, machine, body):  # noqa: F811
    before, volumes = dict(pve.pve.guests), set(pve.volumes)
    _orphan(web, host, pve, session_factory, machine=machine, plan="fail", upid=upid, run=run, **body)
    _settle(session_factory)
    row = _row(session_factory)
    assert row.status == ("failed" if run == "deleted" else "interrupted") and row.finished_at and row.upid and not row.clean_pending
    assert row.outcome == ("lost" if body else "removed")
    if not body:
        assert pve.pve.guests == before and pve.volumes == volumes


def test_a_forgotten_restore_never_touches_what_is_not_ours(web, host, pve, session_factory):  # noqa: F811
    _orphan(web, host, pve, session_factory, vmid="800")
    pve.pve.guests["qemu/800"] = {"name": "mine", "memory": "2048"}
    _settle(session_factory)
    assert _row(session_factory).outcome == "unsure" and not pve.deleted and not pve.freed and "qemu/800" in pve.pve.guests


@pytest.mark.parametrize("upid", [True, False])
def test_a_task_proxmox_forgot_proves_nothing(web, host, pve, session_factory, upid):  # noqa: F811
    _orphan(web, host, pve, session_factory, vmid="800", upid=upid)
    pve.pve.tasks.clear()
    pve.pve.guests["qemu/800"] = {"memory": "128"}
    read, answers = pve.pve._read, ["HTTP 500: temporary failure", "HTTP 400: Parameter verification failed. upid: no such task"]

    def forgot(path):
        if "/tasks/" in path:
            raise RuntimeError(answers[0])
        return read(path)

    pve.pve._read = forgot
    if upid:  # another error says nothing: asked again later
        _settle(session_factory)
        assert _row(session_factory).status == "running"
    answers.pop(0)
    _settle(session_factory)
    row = _row(session_factory)
    assert (row.status, row.outcome, row.clean_pending) == ("interrupted", "unsure", False) and not pve.deleted and not pve.freed


def test_a_forgotten_restore_that_ended_well_is_kept(web, host, pve, session_factory):  # noqa: F811
    _orphan(web, host, pve, session_factory, plan=None)
    task = next(task for task in pve.pve.tasks.values() if task["kind"] == "qmrestore")
    while task["status"] == "running":
        pve.advance(task)
    _settle(session_factory)
    row = _row(session_factory)
    assert (row.status, row.outcome) == ("done", None) and row.volumes and not pve.deleted and "scsi0" in pve.pve.guests["qemu/104"]


def test_a_restore_whose_run_is_active_is_left_alone(web, host, pve, session_factory):  # noqa: F811
    _orphan(web, host, pve, session_factory, run="active")
    guests, calls = dict(pve.pve.guests), len(pve.pve.calls)
    _settle(session_factory)
    assert _row(session_factory).status == "running" and pve.pve.guests == guests and len(pve.pve.calls) == calls


def test_the_watch_leaves_a_run_that_is_still_tidying_up(web, host, pve, session_factory, monkeypatch):  # noqa: F811
    """The removal of the disk ends the run at once, its thread goes on for a while."""
    settled, stop, seen = guest_restores.settle, direct_backup._stop_task, []

    def meanwhile(row):
        with session_factory() as db:
            assert db.get(ExternalBackupRun, 2).status.name == "FAILED" and db.query(GuestRestore).one().status == "running"
        _settle(session_factory)
        return stop(row)

    monkeypatch.setattr(direct_backup, "_stop_task", meanwhile)
    monkeypatch.setattr(guest_restores, "settle", lambda db, row, **kwargs: (seen.append(row.id), settled(db, row, **kwargs)))
    pve.plan, pve.at = "fail", {1: lambda: _pull(host)}
    assert _restore(web, host, 102)["restoration"]["outcome"] == "removed" and len(seen) == 1


def test_the_answer_of_proxmox_was_lost(web, host, pve):  # noqa: F811
    pve.lose_answer = True
    assert _restore(web, host, 102)["status"] == "success" and len(pve.asked) == 1


@pytest.mark.parametrize("lost", [False, True])
def test_pbo_restarts_during_a_restore(web, host, pve, session_factory, lost):  # noqa: F811
    """The process stops (nothing after this line runs): the same task goes on."""

    class Stopped(BaseException):
        pass

    def stop():
        raise Stopped

    pve.at = {1: stop}
    with pytest.raises(Stopped):
        _start(web, host, 102)
    if lost:  # it stopped before it could write the UPID down
        with session_factory() as db:
            db.query(GuestRestore).one().upid = None
            db.commit()
    assert direct_backup.resume_runs(session_factory) == [2]
    run = _get(web, 2)
    assert run["status"] == "success" and len(pve.asked) == 1
    assert "restore_followed_again" in _codes(session_factory)


def test_pbo_restarts_after_the_restore(web, host, pve, session_factory):  # noqa: F811
    _restore(web, host, 102)
    with session_factory() as db:
        run = db.get(ExternalBackupRun, 2)
        run.status, run.finished_at = "RUNNING", None
        db.commit()
    execute_external_backup_run(2)
    assert _get(web, 2)["status"] == "success" and len(pve.asked) == 1


def test_proxmox_silent_then_back(web, host, pve, session_factory):  # noqa: F811
    pve.plan = "fail"
    pve.at = {1: lambda: setattr(host.pve, "down", True)}
    run = _restore(web, host, 102)
    assert run["current_step"] == "restore_proxmox_unreachable" and run["restoration"]["clean_pending"]
    host.pve.down = False
    for _ in range(3):  # the watch: stops the task, then says what is left
        with session_factory() as db:
            guest_restores.settle_leftovers(db)
    left = _get(web, 2)["restoration"]
    assert (left["outcome"], left["clean_pending"]) == ("removed", False)


def test_a_planning_due_during_a_restore_waits(web, host, pve, planned, tick, session_factory):  # noqa: F811
    now = planned()
    seen = []
    pve.at = {1: lambda: seen.extend(tick(now + timedelta(minutes=6)))}
    _restore(web, host, 102)
    assert [status for status, _error in seen] == ["waiting_for_external_backup"]
    assert tick(now + timedelta(minutes=7))[0][0] in {"running", "success"} and _get(web, 3)["status"] == "success"


# --- history, plannings, other modes --------------------------------------------------------------------------------------
def test_a_restore_is_never_taken_for_a_backup(web, host, pve, session_factory):  # noqa: F811
    from app.services import disk_guards, run_retention

    with session_factory() as db:
        db.get(ExternalBackupRun, 1).finished_at = datetime(2020, 1, 1)
        db.commit()
    _restore(web, host, 102)
    with session_factory() as db:
        assert disk_guards.last_backup_at(db) == {1: datetime(2020, 1, 1)}
        assert run_retention.plan(db, run_retention.Policy(mode="per_disk", days=1, keep_per_disk=0, log_detail_days=0)).runs == []
    assert next(item for item in web.get("/api/v1/activity-events/feed").json() if item.get("run_id") == 2)["type"] == "restore"


def test_the_history_can_be_deleted(web, host, pve, session_factory):  # noqa: F811
    _restore(web, host, 102)
    assert web.delete("/api/v1/external-backups/runs/2").status_code == 204
    with session_factory() as db:
        assert db.query(GuestRestore).one().run_id is None and db.query(ScheduledBackupRun).count() == 0


def test_the_confirmation_is_required(web, host, pve):  # noqa: F811
    assert _start(web, host, 102, confirmation=False).status_code == 400
    assert web.post("/api/v1/restores", json={"disk_id": 1, "copy": _file(host, 102), "vmid": "12", "confirmation": True}).status_code == 422


def test_the_routes_need_a_session(client, host):  # noqa: F811
    assert client.get("/api/v1/restores/copies").status_code == 401 and client.post("/api/v1/restores", json={}).status_code == 401


def test_a_disk_is_needed(web, host, pve):  # noqa: F811
    body = {"copy": _file(host, 102), "confirmation": True}
    assert web.post("/api/v1/restores/preview", json=body).status_code == 404
    assert web.post("/api/v1/restores", json=body).status_code == 404


def test_no_name_of_a_machine_in_the_journal(web, host, pve):  # noqa: F811
    run = _restore(web, host, 102, **REPLACE_VM)
    assert "secret-command" not in (run["stdout_log"] or "") + (run["stderr_log"] or "")
