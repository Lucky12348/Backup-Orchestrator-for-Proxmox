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
from pathlib import Path
from subprocess import CompletedProcess
from types import SimpleNamespace

import pytest
from test_direct_backup import STORAGE, vzd  # noqa: F401 - fixtures
from test_direct_mode import host, web  # noqa: F401 - fixtures

from app.models import ExternalDisk

SOURCE = Path(__file__).resolve().parents[3] / "scripts" / "e2e" / "pbo_e2e.py"
spec = importlib.util.spec_from_file_location("pbo_e2e", SOURCE)
e2e = importlib.util.module_from_spec(spec)
sys.modules["pbo_e2e"] = e2e
spec.loader.exec_module(e2e)

FOREIGN = "vzdump-qemu-100-2026_01_02-03_04_05.vma.zst"  # a backup of the operator
DESCRIPTOR = -77


class Files(dict):
    """The simulated folder "dump", with real files behind the names."""

    def __init__(self, folder: Path) -> None:
        super().__init__()
        self.folder = folder

    def __setitem__(self, name, size):
        super().__setitem__(name, size)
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

    def call(self, method, path, body=None, *, timeout=60):
        answer = self.client.request(method, "/api/v1" + path, json=body)
        value = answer.json() if answer.content else None
        if answer.status_code >= 300:
            raise e2e.ApiError(method, path, answer.status_code, value.get("detail"))
        return value

    def get(self, path):
        return self.call("GET", path)

    def post(self, path, body=None, *, timeout=60):
        return self.call("POST", path, {} if body is None else body)


class Commands:
    """pct, qm, pvesm, pvesh and vzdump, on the simulated Proxmox."""

    def __init__(self, host, vzd):  # noqa: F811
        self.host, self.pve, self.vzd, self.lines = host, host.pve, vzd, []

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
            self.pve.guests[key] = {"hostname" if kind == "lxc" else "name": name}
        elif action == "destroy":
            del self.pve.guests[key]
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

    def pvesm(self, action, *options):
        if action == "free":
            self.pve._delete(options[0])
        return ""

    def pvesh(self, action, path, *options):
        if path == "/cluster/resources":
            return json.dumps([{"vmid": int(name.split("/")[1])} for name in self.pve.guests])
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
    closed = False

    def __init__(self, host, session_factory):  # noqa: F811
        self.host, self.sessions = host, session_factory

    def usb(self, action, name):
        assert name == "b" and not (action == "unplug" and self.host.mounted)
        self.host.present = action == "plug"
        with self.sessions() as db:
            disk = db.get(ExternalDisk, 1)
            disk.connected, disk.presence_state, disk.handoff_status = self.host.present, "present" if self.host.present else "absent", None
            db.commit()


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

    def check_sums(self, names):
        for name in names:
            assert (self.dump / f"{name}.sha256").is_file(), name


@pytest.fixture
def bench(web, host, vzd, session_factory, tmp_path, monkeypatch):  # noqa: F811
    folder = tmp_path / "dump"
    folder.mkdir()
    host.files = Files(folder)
    host.files[FOREIGN] = 5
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
    console = e2e.Console(e2e.Redactor())
    made = Simulated({"USB_DISK": "b"}, WebApi(web), e2e.State(tmp_path / "state.json"), console, Usb(host, session_factory), threading.Event(), Commands(host, vzd))
    made.folder, made.host, made.node = folder, host, "pve1"
    made.disk_id, made.storage = 1, STORAGE
    return made


def test_the_scenarios_pass_against_the_api(bench, host):  # noqa: F811
    guests = dict(host.pve.guests)
    retention = bench.disk()["effective_retention"]
    results = e2e.play(bench, [3, 4, 5, 8, 12, 14])
    assert [(item.number, item.status, item.observed) for item in results] == [(number, "PASS", "") for number in (3, 4, 5, 8, 12, 14)]
    assert set(bench.state["ids"]) == {990, 991, 992}

    bench.closing = True
    assert e2e.check_baseline(bench).status == "PASS"
    assert bench.cleanup() == []
    assert os.listdir(bench.folder) == [FOREIGN]  # ours are gone, the one of the operator is there
    assert host.pve.guests == guests
    assert bench.disk()["effective_retention"] == retention
    assert bench.api.get("/external-backups/runs") == [] and not bench.state.leftovers()
    assert not host.mounted and bench.disk()["status"] == "known" and bench.disk()["connected"]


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
