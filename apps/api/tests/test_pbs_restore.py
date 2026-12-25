"""Phase 8.5.1, BACKUP_MODE=pbs: putting one machine back from the main PBS
datastore, through the Proxmox storage of the operator. The common part (what is
refused, what is left) is in test_direct_restore.py; both use restore_fake.py."""

import re
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest
from pbs_fake import FakeClock, FakePBS
from restore_fake import GIB, Restores
from test_direct_backup import _entries, _get, vzd  # noqa: F401 - fixture
from test_direct_mode import host, web  # noqa: F401 - fixtures

from app.core.config import BACKUP_MODE_PBS
from app.models import ExternalBackupRun, ExternalDisk, GuestRestore, InboxItem
from app.services import direct_backup, guest_restores, host_agent, pbs_restore, run_control
from app.services.pbs_client import PBSClient

PRINT = "AA:BB:CC:DD:" + ":".join(["00"] * 28)
OTHER = "FF:BB:CC:DD:" + ":".join(["00"] * 28)
T1, T2 = 1_700_000_000, 1_700_100_000
VM, NEWER = "vm/102/2023-11-14T22:13:20Z", "vm/102/2023-11-16T02:00:00Z"
CT = "ct/103/2023-11-14T22:13:20Z"
NEW = {"copy": VM}
REPLACE = {"copy": VM, "replace": True, "confirm_name": "web"}
STORAGE = {"storage": "pbs-main", "type": "pbs", "server": "pbs.test", "datastore": "main", "fingerprint": PRINT.lower(), "content": "backup", "username": "root@pam"}


@pytest.fixture
def pbs(host, monkeypatch):  # noqa: F811
    fake, clock = FakePBS(), FakeClock()
    fake.add_snapshot("main", "vm/102", T1, size=GIB)
    fake.add_snapshot("main", "ct/103", T1, size=GIB)
    fake.snapshots["main"].append({"backup-type": "host", "backup-id": "nas", "backup-time": T1, "size": 5})
    fake.snapshots["main"].append({"backup-type": "vm", "backup-id": "102", "backup-time": T2})  # being written: no size
    fake.clock = clock
    monkeypatch.setattr(pbs_restore, "PBSClient", lambda settings: PBSClient(settings, transport=httpx.MockTransport(fake.handler), sleep=clock.sleep, monotonic=clock.monotonic))
    return fake


@pytest.fixture
def pve(web, host, vzd, pbs, monkeypatch):  # noqa: F811
    """The installation of the other tests, in PBS mode; the disk is unplugged."""
    host.pve.guests["qemu/102"] = {"name": "web", "scsi0": "local-lvm:vm-102-disk-0,size=2G", "net0": "virtio=AA:BB,bridge=vmbr0"}
    host.pve.guests["lxc/103"] = {"hostname": "files", "unprivileged": "1", "rootfs": "local-lvm:vm-103-disk-0,size=4G", "net0": "name=eth0,bridge=vmbr1,hwaddr=AA:CC"}
    fake = Restores(host, vzd)
    fake.pbs, fake.stores["pbs-main"] = pbs, {"type": "pbs", "content": {"backup"}, "avail": GIB, "total": GIB, "active": 1}
    fake.pve.storages["pbs-main"] = dict(STORAGE)
    settings = replace(
        host_agent.get_settings(), backup_mode=BACKUP_MODE_PBS, pbs_mode="api", pbs_api_url="https://pbs.test:8007/api2/json", pbs_token_id="pbo@pbs!pbo",
        pbs_token_secret="pbs-secret", pbs_datastore="main", pbs_fingerprint=PRINT, pbs_task_timeout_seconds=600,
    )  # fmt: skip
    fake.settings = settings
    for module in ("engines", "host_agent", "proxmox_client", "direct_backup", "guest_restores", "restore_plan", "proxmox_sync", "pbs_restore", "external_backups"):
        monkeypatch.setattr(f"app.services.{module}.get_settings", lambda: fake.settings)
    idle = SimpleNamespace(inspect_external_export_objects=lambda: SimpleNamespace(payload={"active": False}))
    monkeypatch.setattr("app.services.external_backups.get_external_backup_agent_bridge", lambda: idle)
    host.calls_before = len(host.calls)
    host.pve.calls.clear()
    return fake


def _codes(session_factory) -> list[str]:
    """Every line of PBO has one; those of the simulated PBS have no date, unlike the real ones."""
    entries = [entry for entry in _entries(session_factory) if entry["source"] == "pbo" and not re.match(r"verify |vm/102/|Failed to verify|TASK ", entry["text"])]
    assert all(entry["code"] for entry in entries), entries
    return [entry["code"] for entry in entries]


def _preview(web, **body):  # noqa: F811
    answer = web.post("/api/v1/restores/preview", json=body)
    assert answer.status_code == 200, answer.json()
    return answer.json()


def _start(web, **body):  # noqa: F811
    return web.post("/api/v1/restores", json={"confirmation": True, **body})


def _restore(web, **body) -> dict:  # noqa: F811
    answer = _start(web, **body)
    assert answer.status_code == 200, answer.json()
    return _get(web, answer.json()["run_id"])


def _refusals(web, **body) -> set[str]:  # noqa: F811
    """The same in the window and at the start: no run is created."""
    seen = {item["code"] for item in _preview(web, **body)["reasons"]}
    answer = _start(web, **body)
    assert answer.status_code == 409 and {item["code"] for item in answer.json()["detail"]["reasons"]} >= seen
    return seen


# --- the list ----------------------------------------------------------------------------------------
def test_the_backups_of_the_datastore_then_of_the_disks(web, pve, pbs, session_factory):  # noqa: F811
    pbs.snapshots["main"][0]["verification"] = {"state": "ok", "upid": f"UPID:pbs:00000001:00000001:00000000:{T2:08X}:verify:main:root@pam:"}
    with session_factory() as db:
        disk = db.get(ExternalDisk, 1)
        disk.contents_cache = {"items": [], "snapshots": [f"vm/102/{T2}", f"vm/102/{T1}", f"host/nas/{T1}"]}
        disk.damaged_snapshots = [{"key": f"vm/102/{T1}", "group": "vm/102"}]
        disk.pbs_datastore_name, disk.connected = "pbo-a", False
        name = disk.display_name
        db.commit()
    copies = web.get("/api/v1/restores/copies", params={"guest": "vm/102"}).json()
    assert [(item["copy"], item["restorable"], item["disk_name"], item["datastore"], item["verified"], item["connected"]) for item in copies] == [
        (NEWER, False, name, "pbo-a", None, False),
        (VM, True, None, "main", "ok", True),
        (VM, False, name, "pbo-a", "damaged", False),
    ]
    assert copies[1] | {"name": "web", "exists": True} == copies[1] | {"verified_at": "2023-11-16T02:00:00Z", "size_bytes": GIB, "name": "web", "exists": True}
    assert {item["guest"] for item in web.get("/api/v1/restores/copies").json()} == {"vm/102", "ct/103"}
    pbs.calls.clear()
    assert len(web.get("/api/v1/restores/copies", params={"disk_id": 1}).json()) == 2 and not pbs.calls


def test_pbs_does_not_answer(web, pve, pbs, monkeypatch):  # noqa: F811
    monkeypatch.setattr(pbs, "_route", lambda *args: (_ for _ in ()).throw(LookupError("gone")))
    answer = web.get("/api/v1/restores/copies")
    assert (answer.status_code, answer.json()["detail"]["code"]) == (502, "pbs_unreachable")
    assert _refusals(web, **NEW) == {"pbs_unreachable"}


# --- a new number ------------------------------------------------------------------------------------
@pytest.mark.parametrize(("copy", "kind", "archive"), [(VM, "qemu", "archive"), (CT, "lxc", "ostemplate")])
def test_a_machine_goes_to_a_new_number(web, host, pve, pbs, session_factory, copy, kind, archive):  # noqa: F811
    seen = _preview(web, copy=copy)
    assert (seen["vmid"], seen["unique"], seen["needs_mount"], seen["reasons"], seen["verified"]) == ("104", True, False, [], None)
    before = dict(pve.pve.guests)
    run = _restore(web, copy=copy, auto_eject_after_success=True)
    assert (run["status"], run["kind"], run["disk_id"], run["auto_eject_after_success"]) == ("success", "restore", None, False)
    assert (run["source_datastore"], run["target_datastore"]) == ("main", "pve1")
    asked = pve.asked[0]
    assert asked[0] == kind and asked[1][archive] == f"pbs-main:backup/{copy}" and asked[1]["unique"] == 1 and "force" not in asked[1]
    assert {name: pve.pve.guests[name] for name in before} == before and f"{kind}/104" in pve.pve.guests
    assert not pbs.verify_calls  # nothing is destroyed: PBS checks what it reads
    assert _codes(session_factory) == ["run_created_restore", "run_starting_restore", "restore_to_new", "restore_task_started", "restore_done"]
    assert len(host.calls) == host.calls_before  # no disk: no mount, no eject, no agent
    assert not pve.pve.calls  # and no storage of Proxmox is created nor changed


def test_a_run_without_a_disk_everywhere(web, pve, session_factory):  # noqa: F811
    _restore(web, **NEW)
    listed = web.get("/api/v1/external-backups/runs").json()[0]
    assert (listed["disk_id"], listed["disk_name"], listed["kind"]) == (None, None, "restore")
    entry = next(item for item in web.get("/api/v1/activity-events/feed").json() if item["type"] == "restore")
    assert (entry["disk_id"], entry["disk_label"], entry["status"]) == (None, None, "success")
    assert web.get("/api/v1/external-backups/runs/1/log").status_code == 200
    assert web.get("/api/v1/disks").status_code == web.get("/api/v1/vms").status_code == web.get("/api/v1/overview").status_code == 200
    assert web.post("/api/v1/settings/retention/preview", json={"mode": "per_disk", "keep_per_disk": 1, "days": 30, "log_detail_days": 0}).status_code in {200, 422}
    assert web.delete("/api/v1/external-backups/runs/1").status_code == 204


def test_the_notification_names_the_datastore(web, pve, session_factory, monkeypatch):  # noqa: F811
    monkeypatch.setattr("app.services.notification_engine._session_factory", session_factory)
    _restore(web, **NEW)
    with session_factory() as db:
        item = db.query(InboxItem).one()
        assert (item.event, item.params["disk"], item.params["guest"]) == ("restore_completed", "PBS main", "vm/104")


def test_several_disks_are_one_progress(web, pve):  # noqa: F811
    pve.saved["qemu/102"]["scsi1"] = "local-lvm:vm-102-disk-1,size=2G"
    seen = {}
    pve.at = {2: lambda: seen.update(_get(web, 1)["restoration"])}
    _restore(web, **NEW)
    assert (seen["percent"], seen["written_bytes"]) == (25, GIB)


# --- the Proxmox storage ---------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "change",
    [
        {"fingerprint": OTHER},
        {"datastore": "second"},
        {"namespace": "homes"},
        {"fingerprint": None, "server": "192.0.2.9"},
        {"fingerprint": None, "port": 8008},
        {"type": "dir"},
    ],
)
def test_another_storage_is_never_used(web, pve, change):  # noqa: F811
    pve.pve.storages["pbs-main"].update(change)
    assert _refusals(web, **NEW) == {"pbs_storage_missing"}
    reason = _preview(web, **NEW)["reasons"][0]
    assert (reason["server"], reason["port"], reason["datastore"], reason["fingerprint"]) == ("pbs.test", 8007, "main", PRINT)
    assert not pve.asked and not web.get("/api/v1/external-backups/runs").json()


@pytest.mark.parametrize("change", [{"server": "192.0.2.9"}, {"fingerprint": None}, {"fingerprint": None, "server": "PBS.test", "port": "8007"}])
def test_the_same_server_under_another_name(web, pve, change):  # noqa: F811
    """The same certificate, or the same address when it is not known."""
    pve.pve.storages["pbs-main"].update(change)
    assert _preview(web, **NEW)["reasons"] == []


def test_two_names_of_one_address(monkeypatch):
    known = {"a.test": "192.0.2.7", "192.0.2.7": "192.0.2.7", "b.test": "192.0.2.8"}
    monkeypatch.setattr("socket.getaddrinfo", lambda name, port: [(0, 0, 0, "", (known[name], 0))])
    assert pbs_restore._same_host("a.test", "192.0.2.7") and not pbs_restore._same_host("b.test", "a.test")


@pytest.mark.parametrize(
    ("change", "code"),
    [
        (lambda pve: pve.stores.pop("pbs-main"), "pbs_storage_off"),
        (lambda pve: pve.stores["pbs-main"].update(active=0), "pbs_storage_off"),
        (lambda pve: pve.hidden.add(VM), "copy_not_visible"),
        (lambda pve: pve.privileges.discard("Datastore.Allocate"), "pve_permission_missing"),
        (lambda pve: pve.privileges.discard("VM.Allocate"), "pve_permission_missing"),
        (lambda pve: pve.pbs.snapshots["main"].pop(0), "copy_missing"),
        (lambda pve: pve.pbs.snapshots["main"][0].update(verification={"state": "failed"}), "copy_damaged"),
        (lambda pve: pve.saved["qemu/102"].update(usb0="host=1-2"), "needs_root"),
    ],
)
def test_refusals(web, pve, change, code):  # noqa: F811
    change(pve)
    assert _refusals(web, **NEW) == {code}
    assert not pve.asked


@pytest.mark.parametrize(
    ("fingerprint", "key", "unreadable", "allowed"),
    [
        (PRINT, None, False, False),
        (PRINT, OTHER.lower(), False, False),
        (PRINT, PRINT.lower(), False, True),
        ("1", OTHER, True, False),  # which key is not known: only the reading says it
        ("1", OTHER, False, True),
        (PRINT, "1", True, False),
    ],
)
def test_an_encrypted_backup_needs_its_key(web, pve, pbs, fingerprint, key, unreadable, allowed):  # noqa: F811
    pbs.snapshots["main"][0]["fingerprint"] = fingerprint
    if key:
        pve.pve.storages["pbs-main"]["encryption-key"] = key
    if unreadable:
        pve.unreadable.add(VM)
    assert {item["code"] for item in _preview(web, **NEW)["reasons"]} == (set() if allowed else {"copy_encrypted"})
    if not allowed:
        assert _refusals(web, **NEW) == {"copy_encrypted"} and not pve.asked


def test_the_storage_that_has_the_key_is_used(web, pve, pbs):  # noqa: F811
    pbs.snapshots["main"][0]["fingerprint"] = PRINT
    pve.pve.storages["z-key"] = {**STORAGE, "storage": "z-key", "encryption-key": PRINT}
    pve.stores["z-key"] = dict(pve.stores["pbs-main"])
    _restore(web, **NEW)
    assert pve.asked[0][1]["archive"] == f"z-key:backup/{VM}"


# --- replacing a machine -----------------------------------------------------------------------------------
def test_a_replacement_waits_for_the_verification_of_pbs(web, pve, pbs, session_factory):  # noqa: F811
    run = _restore(web, **REPLACE)
    assert run["status"] == "success" and pve.asked[0][1]["force"] == 1 and "unique" not in pve.asked[0][1]
    assert pbs.verify_calls == [{"store": "main", "ignore-verified": False, "backup-type": "vm", "backup-id": "102", "backup-time": T1}]
    assert _codes(session_factory)[2:4] == ["restore_verifying", "restore_to_replace"]
    _restore(web, **REPLACE)  # verified now: not twice
    assert len(pbs.verify_calls) == 1 and "restore_verified_by_pbs" in _codes(session_factory)


@pytest.mark.parametrize(("bad", "step"), [(True, "restore_copy_damaged"), (False, "restore_copy_unverified")])
def test_a_backup_that_is_not_good_replaces_nothing(web, pve, pbs, session_factory, bad, step):  # noqa: F811
    if bad:
        pbs.corrupt = {f"vm/102/{T1}"}
    else:
        pbs.verify_exitstatus = "unable to open the datastore"
    before = dict(pve.pve.guests)
    run = _restore(web, **REPLACE)
    assert (run["status"], run["current_step"]) == ("failed", step)
    assert not pve.asked and pve.pve.guests == before
    _codes(session_factory)


def test_cancelled_during_the_verification(web, pve, pbs):  # noqa: F811
    pbs.task_polls = 50
    route = pbs._route

    def look(method, path, body, params):
        if path.endswith("/status"):
            run_control.request(1)
        return route(method, path, body, params)

    pbs._route = look
    run = _restore(web, **REPLACE)
    assert (run["status"], run["current_step"], run["restoration"]["status"]) == ("failed", "cancelled", "cancelled")
    assert not pve.asked and any(method == "DELETE" and path.startswith("nodes/localhost/tasks/") for method, path, _ in pbs.calls)


def test_pbo_restarts_during_the_verification(web, pve, pbs, session_factory, monkeypatch):  # noqa: F811
    class Stopped(BaseException):
        pass

    real = pbs_restore.PBSClient

    def stopping(settings):
        client = real(settings)
        client.wait_for_task = lambda *args, **kwargs: (_ for _ in ()).throw(Stopped())
        return client

    monkeypatch.setattr(pbs_restore, "PBSClient", stopping)
    with pytest.raises(Stopped):
        _start(web, **REPLACE)
    monkeypatch.setattr(pbs_restore, "PBSClient", real)
    assert direct_backup.resume_runs(session_factory, frozenset({"backup"})) == []
    assert direct_backup.resume_runs(session_factory, frozenset({"restore"})) == [1]
    assert _get(web, 1)["status"] == "success" and len(pbs.verify_calls) == 1 and len(pve.asked) == 1


@pytest.mark.parametrize(
    ("change", "body", "code"),
    [
        (lambda pve: None, {"confirm_name": "Web"}, "name_mismatch"),
        (lambda pve: pve.running.add("qemu/102"), {}, "machine_running"),
        (lambda pve: pve.pve.guests["qemu/102"].update(scsi5="tank:vm-102-disk-9,size=1G"), {}, "volumes_missing"),
        (lambda pve: pve.snapshots.update({"qemu/102": {"before": {"scsi0": "local-lvm:vm-102-disk-0,size=2G"}}}), {}, "snapshots_not_announced"),
    ],
)
def test_the_rules_of_a_replacement_are_the_same(web, pve, pbs, change, body, code):  # noqa: F811
    change(pve)
    answer = _start(web, **{**REPLACE, **body})
    assert answer.status_code == 409 and code in {item["code"] for item in answer.json()["detail"]["reasons"]}
    assert not pbs.verify_calls and not pve.asked


# --- what is left --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("release", ["9.2.15", "9.2.16"])
@pytest.mark.parametrize("copy", [VM, CT])
@pytest.mark.parametrize("cancel", [False, True])
def test_nothing_is_left(web, pve, release, copy, cancel):  # noqa: F811
    before, volumes = dict(pve.pve.guests), set(pve.volumes)
    pve.release = release
    if cancel:
        pve.at = {1: lambda: run_control.request(1)}
    else:
        pve.plan = "fail"
    run = _restore(web, copy=copy, vmid="800")
    assert (run["current_step"], run["restoration"]["outcome"], run["restoration"]["commands"]) == ("cancelled" if cancel else "restore_failed", "removed", [])
    assert pve.pve.guests == before and pve.volumes == volumes


def test_a_killed_restore_keeps_its_lock(web, pve):  # noqa: F811
    """`restore_proxmox_backup_archive` writes the lock again, in every version."""
    pve.plan = "killed"
    left = _restore(web, **NEW, vmid="800")["restoration"]
    assert (left["outcome"], left["commands"]) == ("left", ["qm unlock 800", "pvesm free local-lvm:vm-800-disk-0", "qm destroy 800"])
    assert not pve.deleted and not pve.freed


def test_the_watch_goes_on_and_tidies_up(web, pve, session_factory):  # noqa: F811
    import asyncio

    pve.plan, pve.busy = "stuck", 1
    assert _restore(web, **NEW, vmid="800")["restoration"]["clean_pending"]

    async def twice():
        task = asyncio.create_task(guest_restores.watch(session_factory, 0.01))
        for _ in range(300):
            await asyncio.sleep(0.01)
            with session_factory() as db:
                if db.query(GuestRestore).one().outcome == "removed":
                    break
        task.cancel()

    asyncio.run(twice())
    assert "qemu/800" not in pve.pve.guests and _get(web, 1)["restoration"]["outcome"] == "removed"


def test_one_run_at_a_time(web, pve, session_factory):  # noqa: F811
    seen = {}
    pve.at = {1: lambda: seen.update(second=_start(web, copy=CT).status_code)}
    _restore(web, **NEW)
    assert seen["second"] == 409 and len(pve.asked) == 1
    with session_factory() as db:
        assert db.query(ExternalBackupRun).count() == 1


def test_the_password_of_the_storage_is_never_asked(web, pve, session_factory):  # noqa: F811
    """Proxmox gives none, and PBO says neither its tokens nor any secret."""
    run = _restore(web, **REPLACE)
    text = str(run) + str(web.get("/api/v1/external-backups/runs/1/log").json()) + str(_preview(web, **NEW))
    assert "pbs-secret" not in text and "pve-secret" not in text
