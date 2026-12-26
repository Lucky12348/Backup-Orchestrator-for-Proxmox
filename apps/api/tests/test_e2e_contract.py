"""The end-to-end bench (scripts/e2e/pbo_e2e.py) against the real API of PBO.

CI has no Proxmox host: here the bench talks to the application itself, and the
host is the simulated one of test_direct_backup.py. This proves that the bench
calls the API as it is and reads its answers well. It proves nothing about a real
host: only the bench, on its test machine, does (docs/E2E.md)."""

import importlib.util
import json
import os
import re
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from subprocess import CompletedProcess
from types import SimpleNamespace

import pytest
from restore_fake import Restores
from test_backup_mode_choice import systems  # noqa: F401 - fixture
from test_direct_backup import STORAGE, vzd  # noqa: F401 - fixtures
from test_direct_mode import host, web  # noqa: F401 - fixtures
from test_disk_states import _item, _report
from test_pbs_restore import pbs, pve  # noqa: F401 - fixtures
from test_setup_wizard import ROOT_PASSWORD, fake_pbs  # noqa: F401 - fixture

from app.models import ExternalDisk

SOURCE = Path(__file__).resolve().parents[3] / "scripts" / "e2e" / "pbo_e2e.py"
spec = importlib.util.spec_from_file_location("pbo_e2e", SOURCE)
e2e = importlib.util.module_from_spec(spec)
sys.modules["pbo_e2e"] = e2e
spec.loader.exec_module(e2e)

FOREIGN = "vzdump-qemu-100-2026_01_02-03_04_05.vma.zst"  # a backup of the operator
DESCRIPTOR = -77
PLAYED = [3, 4, 5, 8, 12, 14, 15, 16, 17, 20, 21, 22, 23]


class Files(dict):
    """The simulated folder "dump", with real files behind the names."""

    def __init__(self, folder: Path) -> None:
        super().__init__()
        self.folder = folder
        self.configs = lambda: {}
        self.saved = {}  # backup -> the machine as it was then

    def __setitem__(self, name, size):
        super().__setitem__(name, size)
        if name.endswith(".zst") and name not in self.saved:
            self.saved[name] = dict(self.configs().get("/".join(name.split("-")[1:3]), {}))
        if not (self.folder / name).exists():
            (self.folder / name).write_bytes(bytes(64))

    def pop(self, name, default=None):
        (self.folder / name).unlink(missing_ok=True)
        return super().pop(name, default)

    def __delitem__(self, name):
        (self.folder / name).unlink(missing_ok=True)
        super().__delitem__(name)


class WebApi:
    """`Api` of the bench, over the test client."""

    def __init__(self, client):
        self.client = client

    def call(self, method, path, body=None, *, timeout=60, public=False):
        answer = self.client.request(method, "/api/v1" + path, json=body)
        value = answer.json() if answer.content else None
        if answer.status_code >= 300:
            raise e2e.ApiError(method, path, answer.status_code, value.get("detail"))
        return value

    def get(self, path):
        return self.call("GET", path)

    def post(self, path, body=None, *, timeout=60):
        if path.endswith("/cancel") and self.get(path.removesuffix("/cancel"))["status"] == "failed":
            return None  # already cancelled from inside
        return self.call("POST", path, {} if body is None else body)


class Commands:
    """pct, qm, pvesm, pvesh and vzdump, on the simulated Proxmox."""

    def __init__(self, host, vzd, restores):  # noqa: F811
        self.host, self.pve, self.vzd, self.restores, self.lines = host, host.pve, vzd, restores, []

    def __call__(self, *args, timeout=0, check=True):
        self.lines.append(" ".join(args))
        out = getattr(self, args[0])(*args[1:])
        if out is None and check:
            raise RuntimeError(f"{args}: failed")
        return CompletedProcess(args, 0 if out is not None else 1, out or "")

    def _guest(self, kind, action, vmid, options):
        key = f"{kind}/{vmid}"
        if action == "config":
            config = self.pve.guests.get(key)
            return None if config is None else "\n".join(f"{name}: {value}" for name, value in config.items())
        if action == "create":
            assert not any(name.endswith(f"/{vmid}") for name in self.pve.guests)
            name = options[options.index("--hostname" if kind == "lxc" else "--name") + 1]
            slot, volume = "rootfs" if kind == "lxc" else "scsi0", f"local-lvm:vm-{vmid}-disk-0"
            self.restores.volumes.add(volume)
            net = f"name=eth0,bridge=vmbr0,hwaddr=BC:24:11:00:0{int(vmid) % 10}:01" if kind == "lxc" else f"virtio=BC:24:11:00:0{int(vmid) % 10}:02,bridge=vmbr0"
            self.pve.guests[key] = {"hostname" if kind == "lxc" else "name": name, slot: f"{volume},size=2G", "net0": net, "description": "as created", "unprivileged": "1"}
        elif action == "destroy":
            config = self.pve.guests.pop(key)
            self.restores.volumes -= {str(value).split(",")[0] for value in config.values()}
        elif action == "status":
            return "status: running" if key in self.restores.running else "status: stopped"
        elif action == "set" and options[0] == "--mp0":
            self.restores.volumes.add(f"local-lvm:vm-{vmid}-disk-9")
            self.pve.guests[key]["mp0"] = f"local-lvm:vm-{vmid}-disk-9,mp=/mnt/pbo-e2e,backup=0,size=1G"
        elif action == "set" and options[0] == "--delete":
            volume = self.pve.guests[key].pop(options[1]).split(",")[0]
            if options[1] == "mp0":
                self.pve.guests[key]["unused0"] = volume
            else:
                self.restores.volumes.discard(volume)
        elif action == "set":
            self.pve.guests[key]["lock"] = options[1]
            self.vzd.plan[f"vm/{vmid}"] = "locked"
        elif action == "unlock":
            self.pve.guests[key].pop("lock")
            self.vzd.plan.clear()
        return ""

    def pct(self, action, vmid, *options):
        return self._guest("lxc", action, vmid, options)

    def qm(self, action, vmid, *options):
        return self._guest("qemu", action, vmid, options)

    def lsblk(self, *options):
        return "QM00001\n" + ("WD123ABCD\n" if self.host.present else "")

    def pvesm(self, action, *options):
        if action == "free":
            self.pve._delete(options[0])
        if action == "list":
            return "\n".join(["Volid Format Type Size VMID", *sorted(name for name in self.restores.volumes if f":vm-{options[2]}-" in name)])
        return ""

    def pvesh(self, action, path, *options):
        if path == "/cluster/resources":
            return json.dumps([{"vmid": int(name.split("/")[1])} for name in self.pve.guests])
        if path.endswith("/network"):
            return json.dumps([{"iface": "vmbr0"}])
        if path.startswith("/storage/"):
            return json.dumps(self.pve.storages[path.removeprefix("/storage/")])
        name = path.rsplit("/", 1)[-1]
        (self.pve.protected.add if options[-1] == "1" else self.pve.protected.discard)(name)
        return ""

    def vzdump(self, vmid, *options):
        upid = self.vzd.start(vmid, STORAGE, user="root@pam")
        while self.pve.tasks[upid]["status"] == "running":
            self.vzd.advance(self.pve.tasks[upid])
        return "\n".join(self.pve.tasks[upid]["log"])


class Usb:
    """The USB port of the test host. An eject of PBO also powers the port off: the
    disk is still attached, but the host does not see it any more, and only pulling
    it out and plugging it in again brings it back."""

    closed = False

    def __init__(self, host, session_factory):  # noqa: F811
        self.host, self.sessions = host, session_factory
        self.attached, self.broken, self.orders = True, False, []
        unmount = host.unmount

        def eject(payload):
            answer = unmount(payload)
            if payload.get("spin_down") and not host.mounted:
                host.present = False
            return answer

        host.unmount = eject

    def report(self):
        """A report of the agent, as the host is now. The bench waits before it plugs a
        disk back in (RECONNECT_SECONDS, 0 here): the plug is dated as if it had."""
        plug = {"busnum": 2, "devpath": "3", "port_id": "2-3", "plugged_at": datetime.now(timezone.utc) + timedelta(seconds=17)}
        with self.sessions() as db:
            serial = db.get(ExternalDisk, 1).serial_number
            _report(db, [_item(serial=serial, usb_location=plug)] if self.host.present else [])

    def usb(self, action, name):
        assert name == "b" and not (action == "unplug" and self.host.mounted)
        self.orders.append(action)
        if action == "unplug" and not self.attached:
            raise e2e.UsbFailed("USB unplug b: error: the USB script failed")
        if self.broken or (action == "plug" and self.attached):
            return  # the script says 0 all the same
        seen, self.attached = self.host.present, action == "plug"
        self.host.present = self.attached
        if self.host.present or seen:  # else the kernel says nothing, and no report leaves
            self.report()


class Simulated(e2e.Scenarios):
    folder = host = None

    dump = property(lambda self: self.folder)

    def mounted(self):
        return "/dev/mapper/pbo-wd123abcd" if self.host.mounted else None

    def container(self, name, vmid=None):
        """Without its files: there is no root file system here."""
        if guest := self._find(name):
            return guest
        vmid = self.new_guest(name, "ct", vmid)
        self.sh("pct", "create", str(vmid), "template", "--hostname", e2e.NAME_PREFIX + name)
        self.sync()
        return f"ct/{vmid}"

    def machine(self):
        if guest := self._find("vm"):
            return guest
        vmid = self.new_guest("vm", "vm")
        self.sh("qm", "create", str(vmid), "--name", e2e.NAME_PREFIX + "vm")
        self.sync()
        return f"vm/{vmid}"

    def place(self):
        return "local-lvm"

    def content(self, guest):
        kind, vmid = guest.split("/")
        return self.config(kind, int(vmid))["description"]

    def change(self, guest):
        self.host.pve.guests[guest.replace("vm/", "qemu/").replace("ct/", "lxc/")]["description"] = "changed since"

    def interruptible_restore(self, copy, vmid, *, written=True):
        """The runs end before they answer here: the cancellation comes from inside."""
        if not written:  # PBO is about to be restarted
            return self.start_restore(copy, vmid)
        self.sh.restores.at[1] = lambda: self.api.post(f"/external-backups/runs/{max(run['id'] for run in self.api.get('/external-backups/runs'))}/cancel")
        return self.start_restore(copy, vmid)

    def check_sums(self, names):
        for name in names:
            assert (self.dump / f"{name}.sha256").is_file(), name


@pytest.fixture
def bench(web, host, vzd, session_factory, tmp_path, monkeypatch):  # noqa: F811
    folder = tmp_path / "dump"
    folder.mkdir()
    host.files = Files(folder)
    host.files[FOREIGN] = 5
    restores = Restores(host, vzd)
    restores.saved_of, restores.new_mac = host.files.saved, "BC:24:11:FF:00:01"
    host.files.configs = lambda: host.pve.guests
    host.before_check = lambda name: host.verdict.update({name: ("damaged", "checksum_mismatch")} if any((folder / name).read_bytes()) else {})
    read = host.pve._read

    def named(path):
        """The simulated inventory gives the machines the names they were created with."""
        answer = read(path)
        if match := re.fullmatch(r"nodes/pve1/(qemu|lxc)", path.partition("?")[0]):
            for item in answer:
                config = host.pve.guests[f"{match[1]}/{item['vmid']}"]
                item["name"] = config.get("name") or config.get("hostname") or item["name"]
        return answer

    host.pve._read = named
    open_, close, listdir = os.open, os.close, os.listdir

    def opened(path, *args, **kwargs):
        if path != folder:
            return open_(path, *args, **kwargs)
        host.fail["unmount"] = {"error_code": "disk_in_use", "message": "in use", "params": {"users": [{"pid": 1, "name": "python3"}]}}
        return DESCRIPTOR

    monkeypatch.setattr(e2e.os, "open", opened)
    monkeypatch.setattr(e2e.os, "close", lambda number: host.fail.clear() if number == DESCRIPTOR else close(number))
    monkeypatch.setattr(e2e.os, "listdir", lambda path: [] if path == "/dev/mapper" else listdir(path))
    monkeypatch.setattr("app.services.sync_state.SessionLocal", session_factory)
    # The simulated tasks are 2 s apart whatever the real time: "now" follows them.
    monkeypatch.setattr("app.services.direct_retention.time", SimpleNamespace(time=lambda: vzd.clock + 1, monotonic=time.monotonic, sleep=time.sleep))
    monkeypatch.setattr(e2e, "journals", lambda bench, since: [])
    monkeypatch.setattr(e2e, "WORK", tmp_path)
    monkeypatch.setattr(e2e, "RECONNECT_SECONDS", 0)
    console = e2e.Console(e2e.Redactor())
    made = Simulated({"USB_DISK": "b", "DISK_SERIAL": "WD-123abcd"}, WebApi(web), e2e.State(tmp_path / "state.json"), console, Usb(host, session_factory), threading.Event(), Commands(host, vzd, restores))
    made.folder, made.host, made.node = folder, host, "pve1"
    made.disk_id, made.storage = 1, STORAGE
    return made


def test_the_scenarios_pass_against_the_api(bench, host):  # noqa: F811
    guests = dict(host.pve.guests)
    retention = bench.disk()["effective_retention"]
    results = e2e.play(bench, PLAYED)
    assert [(item.number, item.status, item.observed) for item in results] == [(number, "PASS", "") for number in PLAYED]
    assert set(bench.state["ids"]) == {990, 991, 992, 993, 994, 995}

    bench.closing = True
    assert e2e.check_baseline(bench).status == "PASS"
    assert bench.cleanup() == []
    assert os.listdir(bench.folder) == [FOREIGN]  # ours are gone, the one of the operator is there
    assert host.pve.guests == guests
    assert bench.disk()["effective_retention"] == retention
    assert bench.api.get("/external-backups/runs") == [] and not bench.state.leftovers()
    assert not host.mounted and bench.disk()["status"] == "known" and bench.disk()["connected"]


def test_a_disk_whose_port_was_powered_off_by_an_eject_comes_back(bench, host):  # noqa: F811
    bench.mount()
    bench.eject()
    disk = bench.disk()
    assert (host.present, bench.bridge.attached, disk["connected"], disk["status"]) == (False, True, False, "ejected")
    bench.bridge.usb("plug", "b")  # alone, it changes nothing
    assert not host.present and bench.disk()["status"] == "ejected"

    bench.bridge.orders.clear()
    assert bench.plug()["status"] == "known" and host.present
    assert bench.bridge.orders == ["unplug", "plug"]
    bench.unplug()
    assert bench.plug()["connected"]  # already out: the error of this unplug is expected
    bench.mount()
    bench.locked_disk()
    assert not host.mounted and bench.disk()["direct_disk"]["state"] == "locked"
    bench.mount()
    bench.close_disk()
    assert not host.mounted and bench.disk()["connected"]


def test_a_usb_script_that_does_nothing_is_blamed_once(bench, host, monkeypatch):  # noqa: F811
    monkeypatch.setattr(e2e, "USB_SECONDS", 0.05)
    bench.mount()
    bench.eject()
    bench.bridge.broken = True
    failed, skipped = e2e.play(bench, [14, 3])
    assert (failed.status, skipped.status) == ("FAIL", "SKIP")
    assert "USB script" in failed.expected and "not PBO" in failed.observed
    orders = list(bench.bridge.orders)
    bench.closing = True
    monkeypatch.setattr(e2e.time, "sleep", lambda _seconds: pytest.fail("the cleanup waits again"))
    assert any("USB script" in problem for problem in bench.cleanup())
    assert bench.bridge.orders == orders


def test_an_unplug_that_fails_while_the_disk_is_there_is_not_forgiven(bench, monkeypatch):
    def refused(action, name):
        raise e2e.UsbFailed("USB unplug b: error: the USB script failed")

    monkeypatch.setattr(bench.bridge, "usb", refused)
    with pytest.raises(e2e.UsbFailed):
        bench.plug()


def test_a_failure_is_reported_with_its_journal_and_the_next_scenarios_run(bench, host, vzd):  # noqa: F811
    guest = bench.container("a")
    vzd.plan[guest] = "fail"
    failed, passed = e2e.play(bench, [3, 14])
    assert failed.status == "FAIL" and failed.expected.endswith("succeeds") and "copy_partial" in failed.observed
    assert any("exit code 2" in line for line in failed.logs) and len(failed.logs) <= 10
    assert passed.status == "PASS"


def test_the_bench_refuses_when_pbo_is_busy_or_about_to_be(bench):
    bench.guard_idle()
    event = {"title": "Mine", "disk_serial": bench.disk()["serial_number"], "datastore": "pve1", "recurrence_type": "daily", "window_starts_at": "2026-01-01T00:00:00Z"}
    created = bench.api.post("/planning/events", event)
    upcoming = e2e.timestamp(created["next_occurrence_at"])
    assert upcoming > 0
    bench.api.call("PATCH", f"/planning/events/{created['id']}", {"window_starts_at": e2e.datetime.now(e2e.timezone.utc).isoformat()})
    with pytest.raises(e2e.Refused, match="planning"):
        bench.guard_idle()


def test_the_archive_and_the_version_routes_exist(bench, tmp_path):
    log = tmp_path / "bench.log"
    log.write_text("x")
    bench.state.add("runs", 12345)
    e2e.write_archive(bench, tmp_path / "a.tar.gz", [], 0, log)
    with e2e.tarfile.open(tmp_path / "a.tar.gz") as archive:
        about = json.load(archive.extractfile("about.json"))
        assert about["version"] and "backup_mode" in about
        assert "agents" in json.load(archive.extractfile("agents.json"))
        assert "error" in json.load(archive.extractfile("runs/12345.json"))


def test_updates_asked_from_pbo(client, session_factory, secret_key, monkeypatch, tmp_path):  # noqa: F811
    """Scenario 25, without its container: root is played here, the API is real."""
    from app.core.config import set_settings_overlay_loader
    from app.services import about, app_updates, settings_service

    settings_service.activate_settings_store(session_factory)
    pbo = SimpleNamespace(installed="v0.0.1", tag="", kind="", starts=1)
    results = {
        "good": ("success", "", ""),
        "broken": ("rolled_back", "not_healthy", "the new version does not answer (/health)"),
        "wrong-sum": ("failed", "checksum_mismatch", "the checksum does not match"),
        "no-sum": ("failed", "checksum_missing", "the checksum cannot be downloaded"),
    }
    request = tmp_path / "update-request"
    monkeypatch.setattr(app_updates, "UPDATE_DIR", tmp_path)
    monkeypatch.setattr(app_updates, "PATH_UNIT", tmp_path)
    monkeypatch.setattr(app_updates, "_request_file", lambda: request)
    monkeypatch.setattr(about, "installed_version", lambda: pbo.installed)
    release = lambda refresh=False: {"version": pbo.tag, "url": "", "published_at": None, "prerelease": False, "notes": "", "notes_truncated": False}  # noqa: E731
    monkeypatch.setattr(about, "latest_release", release)

    class Updated(WebApi):
        def get(self, path):
            if request.exists():
                request.unlink()
                state, code, message = results[pbo.kind]
                old, pbo.installed = pbo.installed, pbo.tag if state == "success" else pbo.installed
                pbo.starts += pbo.kind in ("good", "broken")
                report = {"state": state, "from": old, "to": pbo.tag, "code": code, "message": message, "started_at": e2e.datetime.now(e2e.timezone.utc).isoformat()}
                (tmp_path / "status.json").write_text(json.dumps(report), encoding="utf-8")
            with session_factory() as db:
                app_updates.tick(db)
            return super().get(path)

    new = Updated(client)
    new.username, new.password = "e2e", "correct horse battery"
    bench = e2e.Scenarios({}, new, e2e.State(tmp_path / "state.json"), e2e.Console(e2e.Redactor()), SimpleNamespace(), threading.Event(), lambda *args, **options: None)
    destroyed = []
    monkeypatch.setattr(bench, "install_pbo", lambda: (995, new))
    monkeypatch.setattr(bench, "serve_releases", lambda vmid: None)
    monkeypatch.setattr(bench, "publish", lambda vmid, tag, kind, schema: pbo.__dict__.update(tag=tag, kind=kind))
    monkeypatch.setattr(bench, "update_facts", lambda vmid: {"active": "active", "start": str(pbo.starts), "code": pbo.installed, "schema": "1", "left": ""})
    monkeypatch.setattr(bench, "update_journal", lambda vmid: "")
    monkeypatch.setattr(bench, "destroy_guest", destroyed.append)
    try:
        result = e2e.play(bench, [25])[0]
    finally:
        set_settings_overlay_loader(None)
    assert (result.status, result.expected, result.observed) == ("PASS", "", "")
    assert destroyed == [995]


def test_a_new_installation(client, session_factory, secret_key, monkeypatch, tmp_path):  # noqa: F811
    """Scenario 24, without its container: a PBO nobody has opened yet."""
    from app.core.config import set_settings_overlay_loader
    from app.services import settings_service

    monkeypatch.setenv("PBO_BACKUP_MODE", "direct")
    with session_factory() as db:
        settings_service.ensure_backup_mode(db)
        settings_service.ensure_pbs_mode(db)
    settings_service.activate_settings_store(session_factory)
    new = WebApi(client)
    new.username, new.password = "e2e", "correct horse battery"
    bench = e2e.Scenarios({}, new, e2e.State(tmp_path / "state.json"), e2e.Console(e2e.Redactor()), SimpleNamespace(), threading.Event(), lambda *args, **options: None)
    destroyed = []
    monkeypatch.setattr(bench, "install_pbo", lambda: (995, new))
    monkeypatch.setattr(bench, "pairing_of_the_host", dict)
    monkeypatch.setattr(bench, "started_at", lambda vmid: "once")
    monkeypatch.setattr(bench, "destroy_guest", destroyed.append)
    try:
        result = e2e.play(bench, [24])[0]
    finally:
        set_settings_overlay_loader(None)
    assert (result.status, result.expected, result.observed) == ("PASS", "", "")
    assert destroyed == [995]


# --- scenarios 26 and 27: the PBS mode -------------------------------------------------------------
class PbsCommands(Commands):
    """The same, with the storage of the bench on the simulated PBS."""

    def __init__(self, host, vzd, restores, pbs):  # noqa: F811
        super().__init__(host, vzd, restores)
        self.pbs, self.over = pbs, set()

    @staticmethod
    def _iso(epoch):
        return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def _guest(self, kind, action, vmid, options):
        if action == "destroy":
            self.over = set(self.pve.tasks)
        return super()._guest(kind, action, vmid, options)

    def pct(self, action, vmid, *options):
        if action != "exec":
            return super().pct(action, vmid, *options)
        if options[1] == "proxmox-backup-manager":
            return json.dumps([{"upid": upid, "worker_type": task["worker_type"], "status": task["exitstatus"]} for upid, task in self.pbs.tasks.items()])
        assert options[1:5] == ("python3", "-I", "-c", e2e.DAMAGE)
        guest, at = options[-1].rsplit("/", 1)
        self.pbs.corrupt.add(f"{guest}/{int(e2e.timestamp(at))}")
        return "chunk"

    def pvesm(self, action, *options):
        if action != "list" or options[0] != e2e.PBS_STORAGE:
            return super().pvesm(action, *options)
        names = [f"{e2e.PBS_STORAGE}:backup/{item['backup-type']}/{item['backup-id']}/{self._iso(item['backup-time'])}" for item in self.pbs.snapshots["main"] if item["backup-id"] == options[2]]
        return "\n".join(["Volid Format Type Size VMID", *names])

    def pvesh(self, action, path, *options):
        if not path.endswith("/tasks"):
            return super().pvesh(action, path, *options)
        kind, vmid = options[1], options[3]
        found = [task for upid, task in self.pve.tasks.items() if upid not in self.over and (task.get("kind"), task["vmid"]) == (kind, vmid)]
        return json.dumps([{"status": task["exitstatus"], "endtime": 1000} for task in found])

    def vzdump(self, vmid, *options):
        assert options == ("--storage", e2e.PBS_STORAGE, "--mode", "stop")
        kind, name = next((kind, name) for name in self.pve.guests for kind in ("vm", "ct") if name == f"{'qemu' if kind == 'vm' else 'lxc'}/{vmid}")
        at = 1_700_200_000 + 60 * len(self.pbs.snapshots["main"])
        self.pbs.add_snapshot("main", f"{kind}/{vmid}", at)
        self.restores.saved_of[f"{kind}/{vmid}/{self._iso(at)}"] = dict(self.pve.guests[name])
        self.over = set(self.pve.tasks)
        return ""


class SimulatedPbs(Simulated, e2e.PbsMode):
    def restart_pbo(self):
        return 1000  # the restore had ended: nothing to take over


@pytest.fixture
def two_pbos(web, host, vzd, pve, pbs, session_factory, tmp_path, monkeypatch):  # noqa: F811
    """The bench, and the new PBO in PBS mode once its wizard is finished."""
    from app.services.pbs_client import PBSClient

    pve.pve.storages[e2e.PBS_STORAGE] = pve.pve.storages.pop("pbs-main") | {"storage": e2e.PBS_STORAGE}
    pve.stores[e2e.PBS_STORAGE] = pve.stores.pop("pbs-main")
    pve.new_mac = "BC:24:11:FF:00:01"
    read = host.pve._read

    def named(path):
        answer = read(path)
        if match := re.fullmatch(r"nodes/pve1/(qemu|lxc)", path.partition("?")[0]):
            for item in answer:
                config = host.pve.guests[f"{match[1]}/{item['vmid']}"]
                item["name"] = config.get("name") or config.get("hostname") or item["name"]
        return answer

    host.pve._read = named
    client = lambda settings: PBSClient(settings, transport=e2e_transport(pbs), sleep=pbs.clock.sleep, monotonic=pbs.clock.monotonic)  # noqa: E731
    monkeypatch.setattr("app.services.pbs_sync.PBSClient", client)
    monkeypatch.setattr("app.services.pbs_sync.get_settings", lambda: pve.settings)
    monkeypatch.setattr("app.services.sync_state.SessionLocal", session_factory)
    monkeypatch.setattr(e2e, "journals", lambda bench, since: [])
    monkeypatch.setattr(e2e, "WORK", tmp_path)
    console, command = e2e.Console(e2e.Redactor()), PbsCommands(host, vzd, pve, pbs)
    main = Simulated({"PBO_CTID": "105"}, WebApi(web), e2e.State(tmp_path / "state.json"), console, SimpleNamespace(), threading.Event(), command)
    main.node, main.host, main.disk_id = "pve1", host, 1
    side = SimulatedPbs(main, 995, WebApi(web), e2e.NewPbs(994, "pbs.test", "", "", "", ""))
    side.host, main._pbs = host, side
    monkeypatch.setattr(main, "others", dict)
    monkeypatch.setattr(main, "new_journals", lambda: None)
    return main, side


def e2e_transport(fake):
    import httpx

    return httpx.MockTransport(fake.handler)


def test_the_backups_and_restores_of_the_pbs_mode(two_pbos, host, pve, pbs):  # noqa: F811
    main, side = two_pbos
    guests = dict(host.pve.guests)
    results = e2e.play(main, [26, 27])
    assert [(item.number, item.status, item.expected, item.observed) for item in results] == [(26, "PASS", "", ""), (27, "SKIP", "", "")]
    # Everything passed but the last part, which cannot be proven here: no PBO stops.
    assert "ended before PBO had stopped" in results[1].reason
    assert pve.asked and all(value.startswith(f"{e2e.PBS_STORAGE}:backup/") for _, data in pve.asked for value in [data.get("archive") or data["ostemplate"]])
    assert main.state["runs"] == main.state["files"] == []  # nothing for the PBO under test
    assert main.cleanup() == [] and host.pve.guests == guests


def test_a_restore_followed_by_the_new_pbo(two_pbos, monkeypatch):
    main, side = two_pbos
    monkeypatch.setattr(side, "restart_pbo", lambda: 999)
    journal = side.journal
    monkeypatch.setattr(side, "journal", lambda run_id: [*journal(run_id), "PBO follows it again"])
    result = e2e.play(main, [27])[0]  # alone: it makes its own machines and backups
    assert (result.status, result.expected, result.observed) == ("PASS", "", "")


def test_a_restore_that_should_have_been_refused_is_seen(two_pbos, monkeypatch):
    main, side = two_pbos
    monkeypatch.setattr(side, "damage", lambda copy: None)
    result = e2e.play(main, [27])[0]
    assert (result.status, result.observed) == ("FAIL", "('success', 'success')")


def test_the_wizard_of_the_pbs_mode(client, session_factory, secret_key, systems, fake_pbs, monkeypatch, tmp_path):  # noqa: F811
    """Its order, its fields and its answers. Proxmox, PBS and the agent are simulated."""
    from app.core.config import set_settings_overlay_loader
    from app.services import settings_service, setup_probe, setup_wizard
    from app.services.agent_registry import authenticate_callback

    monkeypatch.setenv("PBO_BACKUP_MODE", "pbs")
    with session_factory() as db:
        settings_service.ensure_backup_mode(db)
        settings_service.ensure_pbs_mode(db)
    settings_service.activate_settings_store(session_factory)
    pem = {name: e2e.ssl.DER_cert_to_PEM_cert(name.encode()) for name in ("pve", "pbs", "agent")}
    prints = {name: e2e.colons(e2e.certificate_print(text)) for name, text in pem.items()}
    fake_pbs.datastores = [{"store": e2e.PBS_DATASTORE}]
    probed = []

    def probe(url, token, secret, *, verify_ssl, fingerprint):
        probed.append((token, secret, fingerprint))
        return setup_probe.ProbeResult(api_url=url, version="", fingerprint=prints["pve"], fingerprint_pinned=bool(fingerprint), trust_required=not fingerprint, nodes=["pve"] if fingerprint else [])

    monkeypatch.setattr("app.api.routes.setup.probe_proxmox", probe)
    monkeypatch.setattr(setup_wizard, "pbs_fingerprint", lambda url: {"api_url": url, "fingerprint": prints["pbs"]})
    monkeypatch.setattr("app.services.pbs_api_backend.PBSApiBackend.get_version", lambda self: {"version": "4.0.1"})
    pushed, commands = {}, []

    def command(*args, timeout=0, check=True):
        commands.append(args)
        out = ""
        if args[:2] == ("pct", "push"):
            pushed[args[4]] = Path(args[3]).read_text(encoding="utf-8")
        elif args[-2:] == ("hostname", "-I"):
            out = "192.0.2.8 \n"
        elif args[-2:] == ("cat", f"{e2e.AGENT_DIR}/cert.pem"):
            out = pem["agent"]
        elif args[-1] == "heartbeat":
            token = dict(line.split("=", 1) for line in pushed[f"{e2e.AGENT_DIR}/agent.env"].splitlines())["AGENT_CALLBACK_TOKEN"]
            with session_factory() as db:
                authenticate_callback(db, token)
        elif args[:2] == ("pvesh", "get"):
            out = "[]"
        elif args[:4] == ("pveum", "user", "token", "add"):
            out = json.dumps({"full-tokenid": f"{args[4]}!{args[5]}", "value": "proxmox-secret"})
        return CompletedProcess(args, 0, out)

    new = WebApi(client)
    new.username, new.password = "e2e", "correct horse battery"
    console = e2e.Console(e2e.Redactor())
    bench = e2e.Scenarios({}, new, e2e.State(tmp_path / "state.json"), console, SimpleNamespace(), threading.Event(), command)
    bench.node = "pve"
    monkeypatch.setattr(e2e, "WORK", tmp_path)
    monkeypatch.setattr(e2e, "address_towards", lambda address: "192.0.2.1")
    monkeypatch.setattr(bench, "from_source", lambda path: (SOURCE.parents[2] / path).read_bytes())
    monkeypatch.setattr(bench, "proxmox_certificate", lambda: pem["pve"])
    try:
        bench.finish_wizard(995, new, e2e.NewPbs(994, "192.0.2.7", e2e.plain(prints["pbs"]), ROOT_PASSWORD, "e2e@pbs!pve", "x"))
        assert bench._setup_refusal(new) is None and new.get("/setup/status")["setup_completed"]
        with pytest.raises(e2e.ApiError) as refused:
            new.post("/setup/mode", {"mode": "direct"})
        assert refused.value.code == "mode_final"
    finally:
        set_settings_overlay_loader(None)
    assert probed[0] == ("pbo-e2e@pve!pbo", "proxmox-secret", None) and probed[1][2] == prints["pve"]
    assert bench.state["access"] == ["role", "user", "token"] and bench.state["temporary"] == []
    role = next(args for args in commands if args[:3] == ("pveum", "role", "add"))
    assert role[3] == e2e.PVE_ROLE and set(role[5].split(",")) == set(setup_wizard.PVE_PRIVILEGES)
    # No secret in the arguments of a command, and every one of them is hidden from now on.
    tokens = [line.split("=", 1)[1] for line in pushed[f"{e2e.AGENT_DIR}/agent.env"].splitlines() if "_TOKEN=" in line]
    assert len(tokens) == 2 and not any(token in " ".join(args) for args in commands for token in tokens)
    assert not any(secret in console.redact(f"a {secret} b") for secret in [*tokens, "proxmox-secret"])
