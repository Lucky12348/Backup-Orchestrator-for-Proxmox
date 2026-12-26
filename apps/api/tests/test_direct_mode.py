"""Phase 8.3, BACKUP_MODE=direct: activation, preparing / mounting / ejecting a
disk through the HTTP API, keys, Proxmox storage, removal without eject,
restarts, planning. The host agent and Proxmox are simulated at their edge; the
agent's own guards are tested in apps/agent/tests/test_direct_disk*.py."""

import asyncio
import hashlib
import json
import logging
import time
from dataclasses import replace
from datetime import datetime, timezone
from unittest.mock import patch
from urllib.parse import parse_qs, unquote
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text
from test_disk_guards import _disk, _run
from test_disk_states import ADMIN, _item, _report

from app.core.config import BACKUP_MODE_DIRECT, Settings
from app.core.security import decrypt_value
from app.models import (
    ActivityEvent,
    BackupRunStatus,
    DirectDisk,
    ExternalBackupRun,
    ExternalDisk,
)
from app.models.app_setting import AppSetting
from app.services import direct_disks, engines, events, settings_service, setup_wizard
from app.services.backup_readiness import reset_version_cache
from app.services.host_agent import HostAgentError, HostAgentResult
from app.services.run_log import run_journal, run_kind

RECOVERY = "0A1B2-C3D4E-F5G6H-7J8K9-MNPQR-STVWX-YZ012-34567"
OTHER_RECOVERY = "ZZZZZ-C3D4E-F5G6H-7J8K9-MNPQR-STVWX-YZ012-34567"
NAME = "WD Elements"
CONTENT = {"empty": False, "items": [{"kind": "pbs_datastore", "part": 1, "type": "ext4", "label": None, "size_bytes": 10}], "pbs_datastore": True}


class Host:
    """The agent of the host: one disk, operations over as soon as started
    (`hold` keeps them running), and what a real one would refuse."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.present, self.mounted, self.dead = True, False, False
        self.volume: dict | None = None
        self.key = self.recovery = None
        self.content: dict = {"empty": True, "items": [], "pbs_datastore": False}
        self.refusals: list[dict] = []
        self.operation: dict | None = None
        self.fail: dict[str, dict] = {}  # kind -> {"error_code", "message", "params"}
        self.error: HostAgentError | None = None
        self.hold = False
        self.capabilities = ["direct-disk", "direct-disk-clean-dump", "direct-disk-verify"]
        self.files: dict[str, int] = {}  # folder "dump" of the disk
        self.checks: dict[str, dict] = {}  # job -> verification
        self.verdict: dict[str, tuple] = {}  # name, or number of a machine -> (result, code)
        self.before_check = lambda name: None
        self.steps = 0  # how many times a verification answers "running"
        self.started = 1  # changes when the agent restarts
        self.used, self.total = 1024**3, 2000 * 1024**3

    @property
    def content_id(self) -> str:
        return hashlib.sha256(json.dumps(self.content, sort_keys=True).encode()).hexdigest()

    def kinds(self) -> list[str]:
        return [path for path, _ in self.calls if path != "state"]

    def request(self, method, path, payload=None, params=None):
        if path == "/version":
            return self._answer({"version": "0.3.0", "capabilities": self.capabilities})
        name = path.removeprefix("/direct-disk/")
        self.calls.append((name, payload or {}))
        if self.error is not None:
            raise self.error
        return self._answer(getattr(self, name.replace("-", "_"))(payload))

    def _answer(self, payload):
        return HostAgentResult(True, "ok", None, None, None, None, None, payload)

    def refuse(self, code, message="refused", **params):
        body = {"ok": False, "error_code": code, "message": message, "params": params}
        raise HostAgentError(message, stdout_log=None, stderr_log=None, command_summary=None, execution_cwd=None, return_code=409, status_code=409, payload=body)

    def _operation(self, kind, work):
        if self.operation and self.operation["status"] == "running":
            self.refuse("disk_busy", kind=self.operation["kind"], step="check")
        self.operation = {"kind": kind, "status": "running", "step": "check"}
        self.finish = lambda: self._finish(kind, work)
        if not self.hold:
            self.finish()
        return {"ok": True}

    def _finish(self, kind, work):
        if failure := self.fail.get(kind):
            self.operation = {"kind": kind, "status": "failed", **failure}
        else:
            self.operation = {"kind": kind, "status": "done", "result": work()}

    def state(self, payload):
        answer = {
            "ok": True, "id": "wd123abcd", "mount_path": "/mnt/pbo/wd123abcd", "storage_id": "pbo-wd123abcd",
            "present": self.present, "device": "/dev/sdb" if self.present else None, "size_bytes": 2 * 1024**4,
            "volume_found": self.present and self.volume is not None and payload.get("volume") == self.volume,
            "unlocked": self.mounted, "mounted": self.mounted, "dead": self.dead, "options": [],
            "usage": self._usage() if self.mounted else None,
            "cryptsetup": True, "operation": self.operation,
        }
        if payload.get("describe"):
            answer |= {"refusals": self.refusals, "content": None if self.refusals else {**self.content, "content_id": self.content_id}}
        return answer

    def _usage(self):
        used = self.used + sum(self.files.values())
        return {"total_bytes": self.total, "used_bytes": used, "free_bytes": self.total - used}

    def clean_dump(self, payload):
        """The rules are tested with the agent (test_dump_files.py)."""
        if self.pve.tasks[payload["upid"]]["status"] != "stopped":
            self.refuse("task_running")
        if not self.mounted or payload["volume"] != self.volume:
            self.refuse("volume_missing")
        assert payload["names"] and all(name.endswith((".vma.dat", ".tar.dat", ".tmp", ".log", ".zst.sha256")) for name in payload["names"])
        for name in payload["names"]:
            if name.endswith((".log", ".sha256")) and any(f"{name.split('.')[0]}.{ext}.zst" in self.files for ext in ("vma", "tar")):
                self.refuse("file_refused")
        removed = [name for name in payload["names"] if self.files.pop(name, None) is not None]
        return {"ok": True, "removed": removed}

    def verify(self, payload):
        """The reading itself is tested with the agent (test_verify_dump.py)."""
        job, name = payload["job"], payload["name"]
        if job not in self.checks:
            self.before_check(name)
            if not self.mounted or payload["volume"] != self.volume:
                self.refuse("volume_missing" if self.present else "disk_absent")
            if name not in self.files:
                self.refuse("file_missing")
            self.checks[job] = {"left": self.steps, "name": name, "cancelled": False}
        check = self.checks[job]
        size = self.files.get(name, 0)
        answer = {"ok": True, "job": job, "started": self.started, "total": size}
        if check["cancelled"]:
            return {**answer, "status": "cancelled", "bytes": 0}
        if check["left"] > 0:
            check["left"] -= 1
            return {**answer, "status": "running", "bytes": size // 2}
        result, code = self.verdict.get(name) or self.verdict.get(name.split("-")[2]) or ("ok", None)
        found = hashlib.sha256(name.encode()).hexdigest()
        if result == "ok" and payload["sha256"] not in (None, found):
            result, code = "damaged", "checksum_mismatch"
        if result != "unverified":
            self.files[f"{name}.sha256"] = 1
        return {**answer, "status": "done", "bytes": size, "result": result, "code": code, "sha256": found if result == "ok" else None}

    def verify_cancel(self, payload):
        if check := self.checks.get(payload["job"]):
            check["cancelled"] = True
        return {"ok": True, "cancelled": check is not None}

    def prepare(self, payload):
        if self.refusals:
            self.refuse(self.refusals[0]["code"])
        if not self.content["empty"] and self.volume != payload["volume"] and payload["erase"] != self.content_id:
            self.refuse("disk_has_data" if payload["erase"] is None else "content_changed", content={**self.content, "content_id": self.content_id})

        def work():
            self.volume, self.key, self.recovery = payload["volume"], payload.get("key"), payload["recovery_key"]
            self.content = {"empty": False, "items": [{"kind": "pbo_disk"}], "pbs_datastore": False}
            return {"recovery_set": bool(self.recovery)}

        return self._operation("prepare", work)

    def mount(self, payload):
        def work():
            assert payload["volume"] == self.volume and payload.get("key") == self.key
            self.mounted, self.dead = True, False
            return {"mounted": True}

        return self._operation("mount", work)

    def unmount(self, payload):
        def work():
            pulled = self.dead
            self.mounted = self.dead = False
            return {"pulled": pulled}

        return self._operation("unmount", work)

    def recovery_key(self, payload):
        def work():
            assert payload["key"] == self.key
            self.recovery = payload["recovery_key"]
            return {"recovery_set": True}

        return self._operation("recovery_key", work)


class Proxmox:
    """Storages, and vzdump tasks that advance by one frame each time their
    status is read (`Task` in test_direct_backup.py writes the frames)."""

    def __init__(self) -> None:
        self.guests: dict[str, dict] = {}  # "qemu/100" -> its configuration
        self.tasks: dict[str, dict] = {}
        self.launch = None  # POST vzdump -> UPID
        self.advance = lambda task: None
        self.uptime = 10**6
        self.storage_down = False
        self.protected: set[str] = set()  # names of files
        self.zone = "Europe/Paris"
        self.inventory_down = False
        self.storages: dict[str, dict] = {"local": {"storage": "local", "type": "dir", "path": "/var/lib/vz"}}
        self.calls: list[tuple] = []
        self.down = False
        self.restores = None  # restore_fake.Restores: what a restore asks and changes

    def request(self, method, path, *, data=None):
        if self.down:
            raise RuntimeError("HTTP 596: no answer")
        if self.restores is not None and (found := self.restores.request(method, path, data)) is not None:
            return found[0]
        if method == "GET":
            return self._read(path)
        if path.endswith("/vzdump"):
            self.calls.append((method, path, dict(data)))
            return self.launch(data)
        if method == "DELETE" and "/content/" in path:
            return self._delete(unquote(path.rsplit("/", 1)[-1]))
        if method == "DELETE":
            self.calls.append((method, "task", unquote(path.rsplit("/", 1)[-1])))
            self.tasks[unquote(path.rsplit("/", 1)[-1])]["stop"] = True
            return None
        self.calls.append((method, path, dict(data)))
        if method == "POST":
            assert data["storage"] not in self.storages
            self.storages[data["storage"]] = dict(data)
        else:
            self.storages[path.removeprefix("storage/")].update(data)
        return None

    def _delete(self, volume):
        """free_image of the "dir" storages, then its small files."""
        self.calls.append(("DELETE", "volume", volume))
        name = volume.rsplit("/", 1)[-1]
        if name in self.protected:
            raise RuntimeError(f"HTTP 500: can't remove protected volume '{volume}'")
        del self.host.files[name]
        self.host.files.pop(f"{name.split('.')[0]}.log", None)
        upid = f"UPID:pve1:0000{len(self.tasks):04X}:0000ABCD:{int(time.time()):08X}:imgdel:{name.split('-')[2]}@pbo:pbo@pve!pbo:"
        self.tasks[upid] = {"vmid": "", "kind": "imgdel", "storage": "", "status": "stopped", "exitstatus": "OK", "frame": 0, "log": []}
        return upid

    def deleted(self):
        return [call[2].rsplit("/", 1)[-1] for call in self.calls if call[:2] == ("DELETE", "volume")]

    def _read(self, path):
        path, _, query = path.partition("?")
        asked = {key: values[0] for key, values in parse_qs(query).items()}
        parts = [unquote(part) for part in path.split("/")]
        if parts == ["storage"]:
            return [dict(item) for item in self.storages.values()]
        assert parts[:2] == ["nodes", "pve1"], path
        if parts[2] == "status":
            return {"uptime": self.uptime}
        if parts[2] == "time":
            return {"timezone": self.zone}
        if parts[2] in {"qemu", "lxc"} and len(parts) == 3:
            if self.inventory_down:
                raise RuntimeError("HTTP 500: got timeout")
            known = [(name.split("/")[1], config) for name, config in self.guests.items() if name.startswith(parts[2])]
            return [{"vmid": int(vmid), "name": f"machine-{vmid}", "status": "running", "maxdisk": 10 * 1024**3} for vmid, _config in known]
        if parts[2] in {"qemu", "lxc"}:
            if f"{parts[2]}/{parts[3]}" not in self.guests:
                raise RuntimeError(f"HTTP 500: Configuration file 'nodes/pve1/{parts[2]}/{parts[3]}.conf' does not exist")
            return dict(self.guests[f"{parts[2]}/{parts[3]}"])
        if parts[2] == "storage":
            storage = self.storages[parts[3]]
            if parts[4] == "status":
                enabled = 0 if storage.get("disable") else 1
                return {"enabled": enabled, "active": 1 if enabled and self.host.mounted and not self.storage_down else 0}
            return [self._backup(parts[3], name, size) for name, size in self.host.files.items() if name.endswith((".vma.zst", ".tar.zst"))]
        if len(parts) == 3:
            return [
                {"upid": upid, "status": "running"} if task["status"] == "running" else {"upid": upid, "endtime": 1, "status": "OK"}
                for upid, task in self.tasks.items()
                if task["kind"] != "imgdel" and (asked["source"] == "all" or task["status"] == "running") and asked.get("vmid") in (None, task["vmid"])
            ]
        task = self.tasks[parts[3]]
        if parts[4] == "log":
            start, limit = int(asked["start"]), int(asked["limit"])
            lines = [{"n": n, "t": line} for n, line in enumerate(task["log"], 1)]
            return lines[start : start + limit] or [{"n": 1, "t": "no content"}]
        self.advance(task)
        return {"status": task["status"], **({"exitstatus": task["exitstatus"]} if task["status"] == "stopped" else {})}

    def _backup(self, storage, name, size):
        kind, vmid = name.split("-")[1:3]
        when = datetime.strptime(name.split(".")[0].split("-", 3)[3], "%Y_%m_%d-%H_%M_%S").replace(tzinfo=ZoneInfo(self.zone)).timestamp()
        return {"volid": f"{storage}:backup/{name}", "vmid": int(vmid), "subtype": kind, "size": size, "ctime": int(when), "content": "backup", "notes": "secret note", **({"protected": 1} if name in self.protected else {})}


@pytest.fixture
def host(session_factory, secret_key, monkeypatch):
    """BACKUP_MODE=direct with a host agent and Proxmox simulated at the network."""
    machine, pve = Host(), Proxmox()
    machine.pve, pve.host = pve, machine
    settings = replace(
        Settings(), backup_mode=BACKUP_MODE_DIRECT, host_agent_base_url="https://host:8090", pve_api_url="https://pve:8006",
        pve_api_token_id="pbo@pve!pbo", pve_api_token_secret="pve-secret", pve_node_name="pve1",
    )
    for module in ("engines", "engines.direct", "host_agent", "proxmox_client", "direct_storage", "direct_backup", "direct_contents", "direct_retention", "guest_restores", "restore_plan", "proxmox_sync"):
        monkeypatch.setattr(f"app.services.{module}.get_settings", lambda: settings)
    monkeypatch.setattr("app.services.host_agent.HostAgentClient._request", lambda self, *args, **kwargs: machine.request(*args, **kwargs))
    monkeypatch.setattr("app.services.proxmox_client.ProxmoxClient._request", lambda self, *args, **kwargs: pve.request(*args, **kwargs))
    monkeypatch.setattr("app.services.direct_disks.SessionLocal", session_factory)
    monkeypatch.setattr("app.services.external_backups.SessionLocal", session_factory)
    monkeypatch.setattr("app.services.backup_readiness.effective_settings", lambda db: settings)
    monkeypatch.setattr("app.services.backup_readiness.stored_secret", lambda db, key: "pve-secret")
    monkeypatch.setattr("app.services.direct_disks.POLL_SECONDS", 0)
    monkeypatch.setattr("app.services.proxmox_sync.EMPTY_PAUSE_SECONDS", 0)
    monkeypatch.setattr("app.services.direct_disks._spawn", lambda target, disk_id, resumed: target(disk_id, resumed))
    direct_disks._running.clear()
    reset_version_cache()
    events.bus.reset()
    yield machine
    direct_disks._running.clear()
    reset_version_cache()
    events.bus.reset()


@pytest.fixture
def web(client, session_factory, host):
    client.post("/api/v1/setup/admin", json=ADMIN)
    with session_factory() as db:
        _new_disk(db)
    return client


def _new_disk(db, **values) -> ExternalDisk:
    return _disk(db, **{"trusted": False, "pbs_visible": False, "pbs_handoff_slot": None, "pbs_device_path": None, "presence_state": "present", **values})


def _prepare(web, **body):
    return web.post("/api/v1/disks/1/direct/prepare", json={"encrypt": True, "recovery_key": RECOVERY, **body})


def _read(web) -> dict:
    return next(disk for disk in web.get("/api/v1/disks").json() if disk["id"] == 1)


def _direct(web) -> dict:
    return _read(web)["direct_disk"]


# --- activation ------------------------------------------------------------------------------
def test_an_install_made_with_the_former_variable_keeps_working(db, monkeypatch):
    """PBO_EXPERIMENTAL_DIRECT chose the mode before Phase 8.6; it may still be in pbo.env."""
    monkeypatch.setenv("PBO_EXPERIMENTAL_DIRECT", "1")
    db.add(AppSetting(key="BACKUP_MODE", value="direct"))
    db.commit()
    assert settings_service.ensure_backup_mode(db) == "direct"
    assert settings_service.effective_settings(db).backup_mode == "direct"


@pytest.mark.parametrize("used", ["wizard", "connected", "imported", "run", "prepared"])
def test_an_install_in_use_stays_in_pbs_mode(db, secret_key, used):
    if used == "wizard":
        setup_wizard.save_progress(db, step="done")
        db.get(setup_wizard.SetupProgress, 1).completed_at = datetime.now(timezone.utc)
    elif used == "connected":  # configured before the wizard existed
        from app.services.users import create_first_admin

        create_first_admin(db, **ADMIN)
        settings_service.update_settings(db, {"PVE_API_URL": "https://pve:8006", "PVE_API_TOKEN_ID": "a@pve!b", "PVE_API_TOKEN_SECRET": "x"})
    elif used == "imported":
        settings_service.import_settings_from_env(db, {"TIMEZONE": "Europe/Paris"})
    elif used == "run":
        _run(db, _disk(db))
    else:
        _disk(db, prepared_as_pbs_datastore=True)
    db.commit()
    assert settings_service.ensure_backup_mode(db) == "pbs"
    assert settings_service.ensure_backup_mode(db) == "pbs"


def test_the_wizard_ends_without_pbs(client, session_factory, host, monkeypatch):
    monkeypatch.setattr("app.services.setup_checks.run_all", lambda _settings: [])
    with session_factory() as db:
        settings_service.ensure_backup_mode(db)
    client.post("/api/v1/setup/admin", json=ADMIN)
    assert client.post("/api/v1/setup/mode", json={"mode": "direct"}).status_code == 200
    assert client.get("/api/v1/setup/progress").json()["backup_mode"] == "direct"
    # Public: the first screen, before any account, already lists the steps.
    assert client.get("/api/v1/setup/status").json()["backup_mode"] == "direct"
    assert client.post("/api/v1/setup/complete").json()["detail"]["code"] == "pve_missing"
    with session_factory() as db:
        settings_service.update_settings(db, {"PVE_API_URL": "https://pve:8006", "PVE_API_TOKEN_ID": "a@pve!b", "PVE_API_TOKEN_SECRET": "x"})
    refused = client.get("/api/v1/setup/pbs/candidates")
    assert (refused.status_code, refused.json()["detail"]["code"]) == (409, "backup_mode_not_available")
    assert client.post("/api/v1/setup/complete").json()["completed"] is True
    assert client.get("/api/v1/setup/status").json()["setup_completed"] is True


def test_the_routes_of_this_mode_do_not_exist_in_pbs_mode(client):
    client.post("/api/v1/setup/admin", json=ADMIN)
    for method, path in (("get", ""), ("post", "/prepare"), ("post", "/mount"), ("post", "/recovery-key")):
        answer = client.request(method, f"/api/v1/disks/1/direct{path}", json={"recovery_key": RECOVERY})
        assert (answer.status_code, answer.json()["detail"]["code"]) == (409, "backup_mode_not_available")


def test_the_routes_need_a_session(client, host):
    assert client.get("/api/v1/disks/1/direct").status_code == 401
    assert client.post("/api/v1/disks/1/direct/prepare", json={}).status_code == 401


# --- prepare ------------------------------------------------------------------------------------
def test_prepare_an_empty_disk_then_mount_it(web, session_factory, host):
    assert _direct(web) is None
    looked = web.get("/api/v1/disks/1/direct").json()
    assert looked["content"]["empty"] and looked["refusals"] == [] and looked["resume"] is None
    assert _prepare(web).status_code == 202
    disk = _read(web)
    direct = disk["direct_disk"]
    assert direct["state"] == "mounted" and direct["encrypted"] and direct["recovery_set"] and direct["storage_enabled"]
    assert direct["operation"]["kind"] == "prepare" and direct["operation"]["status"] == "done"
    assert disk["trusted"] and disk["status"] == "known" and (disk["filesystem_used_gb"], disk["filesystem_total_gb"]) == (1, 2000)
    assert host.kinds() == ["prepare", "mount"] and host.recovery == RECOVERY
    with session_factory() as db:
        row = db.query(DirectDisk).one()
        assert decrypt_value(row.key_encrypted) == host.key and len(host.key) == 64 and row.pending is None


def test_the_storage_can_only_write_on_the_mounted_disk(web, host):
    _prepare(web)
    assert host.pve.calls == [
        ("POST", "storage", {
            "storage": "pbo-wd123abcd", "type": "dir", "path": "/mnt/pbo/wd123abcd", "content": "backup", "nodes": "pve1",
            "is_mountpoint": "yes", "create-base-path": 0, "create-subdirs": 0, "disable": 0,
        })
    ]  # fmt: skip


def test_prepare_without_encryption(web, session_factory, host):
    assert _prepare(web, encrypt=False, recovery_key=None).status_code == 202
    direct = _direct(web)
    assert direct["state"] == "mounted" and not direct["encrypted"] and not direct["recovery_set"]
    assert host.key is None and "key" not in host.calls[0][1] and "luks_uuid" not in host.volume
    web.post("/api/v1/disks/1/eject")
    assert _direct(web)["state"] == "ready"


def test_the_key_is_stored_before_the_disk_is_written(web, session_factory, host):
    def dies(payload):
        with session_factory() as db:
            assert decrypt_value(db.query(DirectDisk).one().pending["key_encrypted"]) == payload["key"]
        host.refuse("not_usb")

    host.prepare = dies
    assert _prepare(web).json()["detail"]["code"] == "not_usb"
    with session_factory() as db:
        assert db.query(DirectDisk).one().pending is None  # refused: nothing was written with it


def test_a_disk_with_data_needs_its_name_and_its_exact_content(web, host):
    host.content = CONTENT
    refused = _prepare(web)
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "disk_has_data"
    assert refused.json()["detail"]["params"]["content"]["pbs_datastore"] is True
    assert _direct(web)["state"] == "unprepared" and _direct(web)["operation"] is None  # a refusal leaves no trace
    seen = web.get("/api/v1/disks/1/direct").json()["content"]["content_id"]
    before = len(host.calls)
    for name in (None, "", "wd elements", "WD"):
        assert _prepare(web, erase=seen, confirm_name=name).json()["detail"]["code"] == "decision_name_mismatch"
    assert len(host.calls) == before  # the host was not even asked
    assert _prepare(web, erase="0" * 64, confirm_name=NAME).json()["detail"]["code"] == "content_changed"
    assert _prepare(web, erase=seen, confirm_name=NAME).status_code == 202
    assert _direct(web)["state"] == "mounted"


@pytest.mark.parametrize("code", ["not_usb", "system_disk", "mounted", "storage_member", "swap", "passed_to_guest", "serial_missing", "serial_ambiguous"])
def test_a_refusal_of_the_host_is_answered_with_its_code(web, host, code):
    host.refusals = [{"code": code, "message": code, "params": {}}]
    assert web.get("/api/v1/disks/1/direct").json()["refusals"][0]["code"] == code
    assert _prepare(web, erase="0" * 64, confirm_name=NAME).json()["detail"]["code"] == code
    assert host.volume is None and host.pve.calls == []


@pytest.mark.parametrize(
    ("values", "code"),
    [
        ({"connected": False}, "disk_not_connected"),
        ({"handoff_status": "ejected", "connected": False}, "disk_ejected"),
        ({"capacity_gb": 8}, "disk_too_small"),
        ({"operator_decision": "rejected"}, "disk_operator"),
    ],
)
def test_the_app_refuses_before_asking_the_host(web, session_factory, host, values, code):
    with session_factory() as db:
        for name, value in values.items():
            setattr(db.get(ExternalDisk, 1), name, value)
        db.commit()
    assert _prepare(web).json()["detail"]["code"] == code
    assert host.calls == []


@pytest.mark.parametrize("key", [None, "", "short", RECOVERY.lower(), RECOVERY.replace("-", ""), RECOVERY + "\n", "I" + RECOVERY[1:]])
def test_an_encrypted_disk_needs_a_well_formed_recovery_key(web, host, key):
    answer = _prepare(web, recovery_key=key)
    assert (answer.status_code, answer.json()["detail"]["code"]) == (400, "recovery_key_invalid")
    assert host.calls == []


def test_one_operation_at_a_time(web, host):
    direct_disks._running.add(1)
    for path in ("prepare", "mount"):
        code = web.post(f"/api/v1/disks/1/direct/{path}", json={"recovery_key": RECOVERY}).json()["detail"]["code"]
        assert code == ("disk_busy" if path == "prepare" else "disk_not_prepared")
    assert web.post("/api/v1/disks/1/eject").json()["detail"]["code"] == "disk_busy"
    assert host.kinds() == []


def test_the_progress_is_published(web, host):
    since = events.bus.since(0)[-1].id if events.bus.since(0) else 0
    _prepare(web)
    published = [event for event in events.bus.since(since) if event.type == "disk.updated"]
    assert len(published) >= 4  # started, prepared, storage, over


# --- interrupted ------------------------------------------------------------------------------------
def _hold(web, host, monkeypatch):
    """A preparation still running on the host when the app stops."""
    host.hold = True
    with monkeypatch.context() as patched:
        patched.setattr(direct_disks, "_spawn", lambda target, disk_id, resumed: None)
        assert _prepare(web).status_code == 202
    direct_disks._running.clear()
    host.hold = False


def test_the_app_restarts_during_a_preparation_and_finishes_it(web, session_factory, host, monkeypatch):
    _hold(web, host, monkeypatch)
    host.finish()
    with session_factory() as db:
        direct_disks.reconcile(db)
    direct = _direct(web)
    assert direct["state"] == "mounted" and direct["recovery_set"] and direct["operation"]["status"] == "done"
    assert host.kinds() == ["prepare", "mount"]  # not started a second time


def test_the_host_restarts_during_a_preparation_which_is_then_resumed(web, session_factory, host, monkeypatch):
    _hold(web, host, monkeypatch)
    asked = host.calls[-1][1]
    host.operation = {**host.operation, "status": "interrupted"}
    host.volume, host.content = asked["volume"], {"empty": False, "items": [{"kind": "pbo_disk"}], "pbs_datastore": False}
    with session_factory() as db:
        direct_disks.reconcile(db)
    direct = _direct(web)
    assert direct["operation"]["code"] == "interrupted" and direct["resumable"] and direct["state"] == "unprepared"
    assert web.get("/api/v1/disks/1/direct").json()["resume"] == {"encrypted": True}
    assert _prepare(web, recovery_key=OTHER_RECOVERY).status_code == 202  # nothing to erase, no name to type
    assert host.volume == asked["volume"] and host.key == asked["key"] and host.recovery == OTHER_RECOVERY
    assert _direct(web)["state"] == "mounted"


def test_a_failed_new_preparation_keeps_the_former_key(web, session_factory, host):
    _prepare(web)
    web.post("/api/v1/disks/1/eject")
    key = host.key
    with session_factory() as db:
        db.get(ExternalDisk, 1).connected, db.get(ExternalDisk, 1).handoff_status = True, None
        db.commit()
    host.fail["prepare"] = {"error_code": "wipe_failed", "message": "no", "params": {}}
    seen = web.get("/api/v1/disks/1/direct").json()["content"]["content_id"]
    assert _prepare(web, encrypt=False, recovery_key=None, erase=seen, confirm_name=NAME).status_code == 202
    assert _direct(web)["operation"]["code"] == "wipe_failed" and _direct(web)["state"] == "locked"
    with session_factory() as db:
        assert decrypt_value(db.query(DirectDisk).one().key_encrypted) == key


def test_a_mount_interrupted_by_a_restart_is_done_again(web, session_factory, host):
    _prepare(web)
    host.mounted = False  # the host restarted
    with session_factory() as db:
        db.query(DirectDisk).one().operation = {"kind": "mount", "status": "running", "step": "check"}
        db.commit()
        direct_disks.reconcile(db)
    assert host.mounted and _direct(web)["state"] == "mounted" and _direct(web)["operation"]["status"] == "done"


def test_an_eject_interrupted_by_a_restart_ends_its_run(web, session_factory, host):
    _prepare(web)
    with session_factory() as db:
        from app.services.disk_eject import _create_eject_activity

        run = _create_eject_activity(db, db.get(ExternalDisk, 1), "wd123abcd", "/mnt/pbo/wd123abcd")
        db.query(DirectDisk).one().operation = {"kind": "eject", "status": "running", "step": "sync", "run_id": run.id}
        db.commit()
        direct_disks.reconcile(db)
    assert not host.mounted and _read(web)["status"] == "ejected"
    with session_factory() as db:
        assert db.query(ExternalBackupRun).one().status == BackupRunStatus.SUCCESS


# --- mount, storage --------------------------------------------------------------------------------------
def _eject_and_replug(web, session_factory):
    assert web.post("/api/v1/disks/1/eject").status_code == 200
    with session_factory() as db:
        disk = db.get(ExternalDisk, 1)
        disk.connected, disk.handoff_status = True, None
        db.commit()


def test_mount_again_puts_the_same_storage_back(web, session_factory, host):
    _prepare(web)
    _eject_and_replug(web, session_factory)
    assert _direct(web)["state"] == "locked" and host.pve.storages["pbo-wd123abcd"]["disable"] == 1
    assert web.post("/api/v1/disks/1/direct/mount").status_code == 202
    assert _direct(web)["state"] == "mounted" and host.pve.storages["pbo-wd123abcd"]["disable"] == 0
    assert [call[0] for call in host.pve.calls] == ["POST", "PUT", "PUT"]


def test_a_disk_that_was_not_prepared_cannot_be_mounted(web, host):
    assert web.post("/api/v1/disks/1/direct/mount").json()["detail"]["code"] == "disk_not_prepared"
    assert host.calls == []


@pytest.mark.parametrize("existing", [{"type": "nfs", "path": "/mnt/pbo/wd123abcd"}, {"type": "dir", "path": "/srv"}, {"type": "dir", "path": "/mnt/pbo/wd123abcd"}])
def test_a_storage_pbo_did_not_create_is_never_modified(web, host, existing):
    host.pve.storages["pbo-wd123abcd"] = {"storage": "pbo-wd123abcd", **existing}
    _prepare(web)
    direct = _direct(web)
    assert direct["operation"]["code"] == direct["storage_error"] == "storage_conflict" and not direct["storage_enabled"]
    assert direct["state"] == "mounted" and host.pve.calls == []
    assert web.post("/api/v1/disks/1/eject").status_code == 200 and host.pve.calls == []


def test_our_storage_changed_by_someone_is_left_alone(web, session_factory, host):
    _prepare(web)
    host.pve.storages["pbo-wd123abcd"]["path"] = "/srv/other"
    _eject_and_replug(web, session_factory)
    web.post("/api/v1/disks/1/direct/mount")
    assert _direct(web)["storage_error"] == "storage_conflict" and len(host.pve.calls) == 1


def test_proxmox_down_during_the_mount_is_repaired_by_the_watch(web, session_factory, host):
    host.pve.down = True
    _prepare(web)
    assert _direct(web)["operation"]["code"] == "storage_failed" and _direct(web)["state"] == "mounted"
    host.pve.down = False
    with session_factory() as db:
        direct_disks.reconcile(db)
    assert _direct(web)["storage_enabled"] and _direct(web)["storage_error"] is None


# --- recovery key ------------------------------------------------------------------------------------------
def test_a_new_recovery_key_replaces_the_former_one(web, host):
    _prepare(web)
    assert web.post("/api/v1/disks/1/direct/recovery-key", json={"recovery_key": "bad"}).json()["detail"]["code"] == "recovery_key_invalid"
    assert web.post("/api/v1/disks/1/direct/recovery-key", json={"recovery_key": OTHER_RECOVERY}).status_code == 202
    assert host.recovery == OTHER_RECOVERY and _direct(web)["recovery_set"] and _direct(web)["state"] == "mounted"


def test_an_uncertain_recovery_key_is_never_announced_as_set(web, session_factory, host):
    _prepare(web)
    host.fail["recovery_key"] = {"error_code": "recovery_key_failed", "message": "no", "params": {}}
    web.post("/api/v1/disks/1/direct/recovery-key", json={"recovery_key": OTHER_RECOVERY})
    assert _direct(web)["recovery_set"] is False
    host.fail.clear()
    web.post("/api/v1/disks/1/direct/recovery-key", json={"recovery_key": OTHER_RECOVERY})
    with session_factory() as db:
        db.query(DirectDisk).one().operation = {"kind": "recovery_key", "status": "running", "step": "check"}
        db.query(DirectDisk).one().recovery_set_at = None
        db.commit()
        direct_disks.reconcile(db)
    assert _direct(web)["operation"]["code"] == "recovery_key_interrupted" and _direct(web)["recovery_set"] is False


def test_no_recovery_key_on_a_disk_that_is_not_encrypted(web, host):
    _prepare(web, encrypt=False, recovery_key=None)
    assert web.post("/api/v1/disks/1/direct/recovery-key", json={"recovery_key": RECOVERY}).json()["detail"]["code"] == "not_encrypted"


# --- keys: nowhere but the encrypted column and the request to the agent --------------------------------------
def test_no_key_in_any_output(web, session_factory, host, caplog):
    caplog.set_level(logging.DEBUG)
    answers: list[str] = []

    def call(method, path, **kwargs):
        answers.append(web.request(method, f"/api/v1{path}", **kwargs).text)

    def unreachable(code=None):
        leaked = f"{RECOVERY} {host.key}"
        return HostAgentError(leaked, stdout_log=leaked, stderr_log=leaked, command_summary=leaked, execution_cwd=None, return_code=None, status_code=code)

    prepare, recovery = "/disks/1/direct/prepare", "/disks/1/direct/recovery-key"
    # Bodies FastAPI refuses: its own answer would repeat them.
    call("POST", prepare, json={"encrypt": True, "recovery_key": {"value": RECOVERY}})
    call("POST", prepare, json={"encrypt": "maybe", "recovery_key": RECOVERY})
    call("POST", prepare, json=[RECOVERY])
    call("POST", recovery, json={"recovery_key": RECOVERY * 4})
    call("POST", recovery, content=f'{{"recovery_key": "{RECOVERY}"')
    call("POST", prepare, json={"encrypt": True, "recovery_key": RECOVERY + "!"})
    for error in (unreachable(), unreachable(500), unreachable(422)):
        host.error = error
        call("POST", prepare, json={"encrypt": True, "recovery_key": RECOVERY})
    host.error = None
    call("POST", prepare, json={"encrypt": True, "recovery_key": RECOVERY})
    for error in (unreachable(), unreachable(500)):
        host.error = error
        call("POST", recovery, json={"recovery_key": OTHER_RECOVERY})
    host.error = None
    call("POST", recovery, json={"recovery_key": OTHER_RECOVERY})
    call("POST", "/disks/1/eject")
    for path in ("/disks", "/disks/1/direct", "/disks/alerts", "/external-backups/runs", "/external-backups/runs/1", "/external-backups/runs/1/log",
                 "/external-backups/readiness/1", "/activity-events/feed?days=30", "/inbox", "/notifications/deliveries", "/settings", "/setup/progress"):
        call("GET", path)
    assert host.key and host.recovery == OTHER_RECOVERY  # both really went to the host

    with session_factory() as db:
        tables = [name for (name,) in db.execute(text("SELECT name FROM sqlite_master WHERE type='table'"))]
        database = json.dumps([[str(value) for value in row] for name in tables for row in db.execute(text(f'SELECT * FROM "{name}"'))])
        disk = db.get(ExternalDisk, 1)
        journals = json.dumps([run_journal(run, disk) for run in db.query(ExternalBackupRun)])
    outputs = {
        "answers": "\n".join(answers),
        "logs": "\n".join(f"{record.getMessage()} {record.exc_text or ''} {record.args}" for record in caplog.records) + caplog.text,
        "events": "\n".join(json.dumps(event.data, default=str) for event in events.bus.since(0)),
        "database": database,
        "journals": journals,
        "proxmox": str(host.pve.calls),
    }
    assert len(answers) > 20 and "pbo-wd123abcd" in outputs["proxmox"] and "/mnt/pbo/wd123abcd" in database
    for secret in (host.key, RECOVERY, OTHER_RECOVERY, RECOVERY[:11], host.key[:16]):
        for where, content in outputs.items():
            assert secret not in content, where


# --- eject -----------------------------------------------------------------------------------------------------
def test_eject_a_mounted_disk(web, session_factory, host):
    _prepare(web)
    assert web.post("/api/v1/disks/1/eject").json()["status"] == "ejected"
    assert [body["spin_down"] for path, body in host.calls if path == "unmount"] == [True]
    assert not host.mounted and host.pve.storages["pbo-wd123abcd"]["disable"] == 1
    with session_factory() as db:
        run = db.query(ExternalBackupRun).one()
        disk = db.get(ExternalDisk, 1)
        entries = run_journal(run, disk)["entries"]
        assert run.status == BackupRunStatus.SUCCESS and run.current_step == "ejected" and run_kind(run, disk) == "eject"
        assert [entry["code"] for entry in entries] == ["direct_storage_disabled", "direct_unmounting", "direct_unmounted"]
    assert web.post("/api/v1/disks/1/eject").json()["detail"]["code"] == "disk_already_ejected"


def test_a_disk_in_use_stays_mounted_and_says_by_what(web, session_factory, host):
    _prepare(web)
    host.fail["unmount"] = {"error_code": "disk_in_use", "message": "busy", "params": {"users": [{"pid": 42, "name": "vzdump"}, {"pid": None, "name": "loop3"}]}}
    refused = web.post("/api/v1/disks/1/eject")
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "disk_in_use"
    assert refused.json()["detail"]["params"]["users"][0] == {"pid": 42, "name": "vzdump"}
    disk = _read(web)
    assert disk["status"] == "known" and disk["direct_disk"]["state"] == "mounted"
    assert host.pve.storages["pbo-wd123abcd"]["disable"] == 0 and disk["direct_disk"]["storage_enabled"]  # back in service
    with session_factory() as db:
        run = db.query(ExternalBackupRun).one()
        last = run_journal(run, None)["entries"][-1]
        assert run.current_step == "eject_not_finished"  # listed as an eject, not as a backup
        assert run.status == BackupRunStatus.FAILED and last["code"] == "direct_in_use" and last["params"]["users"] == "vzdump (42), loop3"


def test_every_journal_line_of_an_eject_is_translatable(web, session_factory, host):
    _prepare(web)
    host.pve.down = True
    host.fail["unmount"] = {"error_code": "lock_failed", "message": "cryptsetup said no", "params": {}}
    web.post("/api/v1/disks/1/eject")
    with session_factory() as db:
        entries = run_journal(db.query(ExternalBackupRun).one(), None)["entries"]
    assert [entry["code"] for entry in entries] == ["direct_storage_not_disabled", "direct_unmounting", "direct_eject_failed"]


def test_a_disk_that_was_never_prepared_can_be_ejected(web, host):
    assert web.post("/api/v1/disks/1/eject").json()["status"] == "ejected"
    assert host.kinds() == ["unmount"] and host.pve.calls == []


def test_an_ejected_disk_can_be_reactivated(web, session_factory, host):
    _prepare(web)
    web.post("/api/v1/disks/1/eject")
    with session_factory() as db:
        db.get(ExternalDisk, 1).usb_location = {"port_id": "2-3"}
        db.commit()
    asked: list[str] = []

    def request(method, path, payload=None, params=None):
        asked.append(path)
        return host._answer({"ok": True, "method": "authorized"})

    host.request = request
    with patch("app.core.config.get_settings", engines.get_settings):
        assert web.post("/api/v1/disks/1/reactivate").status_code == 200
    assert asked == ["/disk/reactivate"]
    assert _read(web)["status"] == "known"
    assert _direct(web)["state"] == "locked"


# --- pulled out, restarts of the host, watch -------------------------------------------------------------------------
def test_pulled_out_while_mounted_seen_by_the_report(db, session_factory, host):
    _report(db, [_item()])
    disk = db.query(ExternalDisk).filter_by(serial_number="ROT1").one()
    direct_disks.prepare(db, disk, encrypt=True, recovery_key=RECOVERY, erase=None, confirm_name=None)
    db.expire_all()  # the operation ran in its own session
    host.present, host.mounted, host.dead = False, False, True
    since = events.bus.since(0)[-1].id
    with patch("app.services.notifications.unsafe_removal") as notified:
        _report(db, [])
        _report(db, [])
    db.expire_all()
    assert notified.call_count == 1  # said once
    assert (disk.status, disk.direct.state, disk.handoff_status) == ("pulled", "locked", "pulled")
    assert host.kinds()[-1] == "unmount" and not host.dead  # stale mount and mapping removed
    assert host.pve.storages["pbo-wd123abcd"]["disable"] == 1
    assert [event.type for event in events.bus.since(since)].count("disk.removed") == 1
    assert db.query(ActivityEvent).filter_by(action="unsafe_removal").count() == 1
    host.present = True
    _report(db, [_item()])
    db.expire_all()
    assert (disk.status, disk.direct.state) == ("known", "locked")


def test_pulled_out_seen_by_the_watch(web, session_factory, host):
    _prepare(web)
    host.present, host.mounted = False, False  # systemd already unmounted a disk that is not encrypted
    with session_factory() as db, patch("app.services.notifications.unsafe_removal") as notified:
        direct_disks.reconcile(db)
        direct_disks.reconcile(db)
    assert notified.call_count == 1 and _read(web)["status"] == "pulled"
    assert "unmount" not in host.kinds() and host.pve.storages["pbo-wd123abcd"]["disable"] == 1


def test_the_disk_leaving_during_its_eject_is_not_a_removal(db, session_factory, host):
    _report(db, [_item()])
    disk = db.query(ExternalDisk).filter_by(serial_number="ROT1").one()
    direct_disks.prepare(db, disk, encrypt=True, recovery_key=RECOVERY, erase=None, confirm_name=None)
    db.expire_all()
    assert disk.direct.mounted
    disk.direct.operation = {"kind": "eject", "status": "running"}
    db.commit()
    with patch("app.services.notifications.unsafe_removal") as notified:
        _report(db, [])
    assert notified.call_count == 0 and disk.handoff_status != "pulled"


def test_after_a_restart_of_the_host_the_disk_is_locked(web, session_factory, host):
    _prepare(web)
    host.mounted = False
    with session_factory() as db, patch("app.services.notifications.unsafe_removal") as notified:
        direct_disks.reconcile(db)
    assert notified.call_count == 0 and _direct(web)["state"] == "locked"
    assert host.pve.storages["pbo-wd123abcd"]["disable"] == 1


def test_a_disk_formatted_elsewhere_is_no_longer_prepared(web, session_factory, host):
    _prepare(web)
    _eject_and_replug(web, session_factory)
    host.volume = None
    with session_factory() as db:
        direct_disks.reconcile(db)
    assert _direct(web)["state"] == "unprepared" and _direct(web)["volume_missing"]
    assert web.post("/api/v1/disks/1/direct/mount").json()["detail"]["code"] == "disk_not_prepared"


def test_the_watch_survives_an_agent_that_does_not_answer(web, session_factory, host):
    _prepare(web)
    host.error = HostAgentError("down", stdout_log=None, stderr_log=None, command_summary=None, execution_cwd=None, return_code=None)
    with session_factory() as db:
        direct_disks.reconcile(db)
    assert _direct(web)["state"] == "mounted"  # unknown is not "gone"
    seen: list = []

    async def once():
        task = asyncio.create_task(engines.get_engine().watch(session_factory))
        await asyncio.sleep(0.2)
        seen.append(task.done())
        task.cancel()

    asyncio.run(once())
    assert seen == [False]


# --- what is not available yet --------------------------------------------------------------------------------------------
def test_a_repair_is_politely_refused(web, session_factory, host):
    _prepare(web)
    answer = web.post("/api/v1/disks/1/repair", json={"confirmation": True})
    assert (answer.status_code, answer.json()["detail"]["code"]) == (409, "backup_mode_not_available")
    nothing = web.post("/api/v1/disks/1/verify", json={"confirmation": True})
    assert (nothing.status_code, nothing.json()["detail"]["code"]) == (409, "nothing_to_verify")
    with session_factory() as db:
        assert db.query(ExternalBackupRun).count() == 0


def test_the_integrations_page_has_no_pbs_card(web, host):
    keys = [item["key"] for item in web.get("/api/v1/integrations/health").json()]
    assert keys == ["pve", "agent"]


def test_the_mode_of_the_stored_setting_is_never_direct_by_accident(db):
    assert settings_service.ensure_backup_mode(db) == ""
    assert db.get(AppSetting, "BACKUP_MODE") is None
