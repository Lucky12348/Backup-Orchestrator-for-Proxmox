"""Phase 8.6: the backup mode is chosen in the first-run wizard, takes effect at
once, and is final once the wizard is finished or a disk is prepared."""

import asyncio
import os
import shutil
import subprocess
import threading
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from app.core.config import Settings
from app.models import AssetIgnore, BackupRunStatus, DirectDisk, ExternalBackupMode, ExternalBackupRun, ExternalDisk, VirtualMachine
from app.models.app_setting import AppSetting
from app.models.virtual_machine import VMType
from app.services import engine_watch, setup_checks, setup_wizard, sync_state
from app.services import settings_service as store
from app.services.engines import BackupModeNotAvailable
from app.services.planning_scheduler import DIRECT_MARKER_KEY

ADMIN = {"username": "admin", "password": "correct horse battery"}
PVE = {"PVE_API_URL": "https://pve:8006", "PVE_API_TOKEN_ID": "pbo@pve!pbo", "PVE_API_TOKEN_SECRET": "pve-secret"}
PBS = {
    "PBS_API_URL": "https://pbs:8007", "PBS_TOKEN_ID": "pbo@pbs!pbo", "PBS_TOKEN_SECRET": "pbs-secret", "PBS_FINGERPRINT": "AA",
    "PBS_DATASTORE": "main", "PBS_EXECUTION_VM_ID": 110, "PBS_EXECUTION_VM_NODE": "pve",
}  # fmt: skip


@pytest.fixture(autouse=True)
def _environment(monkeypatch, secret_key):
    monkeypatch.delenv("PBO_BACKUP_MODE", raising=False)
    monkeypatch.setattr(sync_state, "_pbs_state", sync_state.IntegrationSyncState())


@pytest.fixture
def new(client, session_factory):
    """A new install, its account created. The settings follow what is stored."""
    with session_factory() as db:
        assert store.ensure_backup_mode(db) == ""
        store.ensure_pbs_mode(db)
    store.activate_settings_store(session_factory)
    assert client.post("/api/v1/setup/admin", json=ADMIN).status_code == 201
    yield client
    from app.core.config import set_settings_overlay_loader

    set_settings_overlay_loader(None)


def _choose(client, mode):
    answer = client.post("/api/v1/setup/mode", json={"mode": mode})
    detail = answer.json().get("detail")
    return answer.status_code, detail["code"] if isinstance(detail, dict) else answer.json().get("backup_mode")


def _progress(client):
    return client.get("/api/v1/setup/progress").json()


def _disk(db, **values):
    disk = ExternalDisk(serial_number="S1", display_name="Disk", capacity_gb=100, **values)
    db.add(disk)
    db.commit()
    return disk


# --- the step ------------------------------------------------------------------------
def test_nothing_is_selected_by_default_and_nothing_goes_on_before(new):
    status = new.get("/api/v1/setup/status").json()
    assert (status["backup_mode"], status["mode_step"], status["current_step"]) == (None, True, "mode")
    seen = _progress(new)
    assert (seen["backup_mode"], seen["mode_locked"], seen["preselected_mode"]) == (None, None, None)
    # Whatever the page asks, the wizard stays there.
    assert new.put("/api/v1/setup/progress", json={"step": "pve"}).json()["current_step"] == "mode"
    refused = new.post("/api/v1/setup/complete")
    assert (refused.status_code, refused.json()["detail"]["code"]) == (409, "mode_missing")
    # No engine at all: the routes of both modes are closed.
    for method, path in (("get", "/setup/pbs/candidates"), ("get", "/disks/1/direct")):
        answer = new.request(method, f"/api/v1{path}")
        assert (answer.status_code, answer.json()["detail"]["code"]) == (409, "backup_mode_not_available")


def test_the_choice_needs_a_session_and_a_known_mode(client, new):
    assert new.post("/api/v1/setup/mode", json={"mode": "other"}).status_code == 422
    client.cookies.clear()
    assert client.post("/api/v1/setup/mode", json={"mode": "direct"}).status_code == 401
    assert client.get("/api/v1/setup/checks").status_code == 401


def test_the_routes_follow_at_once_and_the_choice_can_change(new):
    pbs_only, direct_only = "/api/v1/setup/pbs/candidates", "/api/v1/disks/1/direct"
    assert _choose(new, "direct") == (200, "direct")
    assert _progress(new)["current_step"] == "agent"
    assert new.get(pbs_only).status_code == 409 and new.get(direct_only).status_code == 404
    assert _choose(new, "pbs") == (200, "pbs")
    assert new.get(pbs_only).json()["detail"]["code"] == "pve_missing" and new.get(direct_only).status_code == 409
    seen = _progress(new)
    assert seen["mode_step"] is True and seen["mode_locked"] is None


def test_what_was_typed_for_pbs_is_forgotten_secret_included(new, session_factory):
    _choose(new, "pbs")
    with session_factory() as db:
        store.update_settings(db, {**PVE, **PBS})
        setup_wizard.save_progress(db, step="pbs", data={"pve": {"node": "pve"}, "pbs": {"api_url": "https://pbs:8007", "token_id": "pbo@pbs!pbo"}})
        db.add(AppSetting(key="meta.datastore_health", value="{}"))
        db.add(VirtualMachine(external_id="110", name="pbs", vm_type=VMType.VM, source="proxmox", node_name="pve", last_backup_at=datetime(2026, 1, 1)))
        db.add(AssetIgnore(source="proxmox", node="pve", vmid="110", ignored=True, reason="infrastructure"))
        db.add(AssetIgnore(source="proxmox", node="pve", vmid="120", ignored=True, reason="mine"))
        db.commit()
    sync_state.get_pbs_sync_state().last_sync_at = datetime(2026, 1, 1)
    assert _choose(new, "direct") == (200, "direct")
    with session_factory() as db:
        kept = {row.key for row in db.scalars(select(AppSetting))}
        assert not kept & set(PBS) and "meta.datastore_health" not in kept
        assert set(PVE) <= kept, "Proxmox serves both modes"
        assert store.stored_secret(db, "PBS_TOKEN_SECRET") is None and store.stored_secret(db, "PVE_API_TOKEN_SECRET") == "pve-secret"
        assert db.get(AppSetting, "PBS_MODE").value == "api"
        assert db.scalar(select(VirtualMachine)).last_backup_at is None
        assert [row.vmid for row in db.scalars(select(AssetIgnore))] == ["120"]
    assert _progress(new)["data"] == {"pve": {"node": "pve"}}
    assert sync_state.get_pbs_sync_state().last_sync_at is None


def test_the_plannings_of_the_direct_mode_are_open_from_the_choice(new, session_factory):
    """Otherwise the next start would close plannings that are already in use."""
    _choose(new, "direct")
    with session_factory() as db:
        assert db.get(AppSetting, DIRECT_MARKER_KEY) is not None


# --- when it is final -------------------------------------------------------------------
@pytest.mark.parametrize("prepared", ["direct", "pbs"])
def test_a_prepared_disk_makes_it_final(new, session_factory, prepared):
    _choose(new, prepared)
    with session_factory() as db:
        disk = _disk(db, prepared_as_pbs_datastore=prepared == "pbs")
        if prepared == "direct":
            db.add(DirectDisk(disk_id=disk.id))
            db.commit()
    other = "pbs" if prepared == "direct" else "direct"
    assert _choose(new, other) == (409, "mode_disk_prepared")
    assert _progress(new)["mode_locked"] == "mode_disk_prepared"
    assert _choose(new, prepared) == (200, prepared), "going on with the same one is not a change"


@pytest.mark.parametrize("busy", ["run", "sync"])
def test_not_while_something_runs(new, session_factory, busy):
    _choose(new, "pbs")
    if busy == "sync":
        sync_state.get_pbs_sync_state().sync_running = True
    else:
        with session_factory() as db:
            db.add(ExternalBackupRun(disk_id=_disk(db).id, mode=ExternalBackupMode.DEDICATED, status=BackupRunStatus.RUNNING, started_at=datetime.now(), target_path="/x", datastore_name="x", created_at=datetime.now()))
            db.commit()
    assert _choose(new, "direct") == (409, "mode_busy")
    assert _progress(new)["backup_mode"] == "pbs"


@pytest.mark.parametrize("mode", ["direct", "pbs"])
def test_the_end_of_the_wizard_makes_it_final(new, session_factory, monkeypatch, mode):
    _choose(new, mode)
    with session_factory() as db:
        store.update_settings(db, {**PVE, **(PBS if mode == "pbs" else {})})
    failing = {"key": "pve", "status": "failed", "code": "pve_unreachable", "params": {}, "commands": []}
    monkeypatch.setattr(setup_checks, "run_all", lambda _settings: [failing])
    refused = new.post("/api/v1/setup/complete")
    assert (refused.status_code, refused.json()["detail"]["code"]) == (409, "checks_failed")
    monkeypatch.setattr(setup_checks, "run_all", lambda _settings: [{**failing, "status": "ok"}])
    assert new.post("/api/v1/setup/complete").json()["completed"] is True
    for wanted in ("pbs", "direct"):
        assert _choose(new, wanted) == (409, "mode_final")
    status = new.get("/api/v1/setup/status").json()
    assert (status["backup_mode"], status["mode_step"]) == (mode, False)
    with session_factory() as db:
        assert store.ensure_backup_mode(db) == mode
    # Finished once: the same request again does not depend on the checks.
    monkeypatch.setattr(setup_checks, "run_all", lambda _settings: [failing])
    assert new.post("/api/v1/setup/complete").json()["completed"] is True


# --- existing installs --------------------------------------------------------------------
@pytest.mark.parametrize("mode", ["pbs", "direct"])
@pytest.mark.parametrize("finished", [True, False])
@pytest.mark.parametrize("environ", [{}, {"PBO_BACKUP_MODE": "other"}, {"PBO_EXPERIMENTAL_DIRECT": "1"}])
def test_an_existing_install_never_sees_the_step(client, session_factory, monkeypatch, mode, finished, environ):
    if environ.get("PBO_BACKUP_MODE"):
        environ = {"PBO_BACKUP_MODE": "pbs" if mode == "direct" else "direct"}
    for key, value in environ.items():
        monkeypatch.setenv(key, value)
    client.post("/api/v1/setup/admin", json=ADMIN)
    with session_factory() as db:
        db.add(AppSetting(key="BACKUP_MODE", value=mode))  # written by an earlier version
        db.commit()
        setup_wizard.save_progress(db, step="pve")
        if finished:
            db.get(setup_wizard.SetupProgress, 1).completed_at = datetime(2026, 1, 1)
            db.commit()
        assert store.ensure_backup_mode(db) == mode
    seen = _progress(client)
    assert (seen["backup_mode"], seen["mode_step"], seen["current_step"]) == (mode, False, "done" if finished else "pve")
    assert seen["preselected_mode"] is None
    for wanted in ("pbs", "direct"):
        assert _choose(client, wanted) == (409, "mode_final")


@pytest.mark.parametrize("value, ticked", [("direct", "direct"), (" PBS ", "pbs"), ("1", None), ("", None)])
def test_the_variable_only_ticks_the_box(new, monkeypatch, value, ticked):
    monkeypatch.setenv("PBO_BACKUP_MODE", value)
    seen = _progress(new)
    assert (seen["preselected_mode"], seen["backup_mode"], seen["current_step"]) == (ticked, None, "mode")
    _choose(new, "pbs")
    assert _progress(new)["preselected_mode"] is None


def test_an_account_made_from_the_environment_does_not_skip_the_choice(client, session_factory):
    from app.services.users import create_first_admin

    with session_factory() as db:
        store.ensure_backup_mode(db)
        create_first_admin(db, **ADMIN)
        store.update_settings(db, PVE)
        assert setup_wizard.setup_completed(db) is False and setup_wizard.current_step(db) == "mode"


# --- the watch ------------------------------------------------------------------------------
class _Engine:
    def __init__(self, name, seen):
        self.name, self.seen = name, seen

    async def watch(self, _factory):
        def pass_():
            self.seen.append(f"{self.name} starts")
            time.sleep(0.3)
            self.seen.append(f"{self.name} ends")

        while True:
            await engine_watch.in_thread(pass_)
            await asyncio.sleep(60)


def test_the_two_watches_never_run_together(monkeypatch):
    seen: list[str] = []
    mode = {"now": ""}

    def engine():
        if not mode["now"]:
            raise BackupModeNotAvailable("")
        return _Engine(mode["now"], seen)

    monkeypatch.setattr(engine_watch, "get_engine", engine)

    def request(wanted):
        with engine_watch.switch():
            seen.append(f"choose {wanted}")
            mode["now"] = wanted

    async def app():
        await engine_watch.start(lambda: None)
        assert engine_watch._task is None, "no mode yet: nothing is watched"
        await asyncio.to_thread(request, "pbs")
        await asyncio.sleep(0.1)  # its first pass is in progress
        await asyncio.to_thread(request, "direct")
        await asyncio.sleep(0.5)
        engine_watch.cancel()

    asyncio.run(app())
    assert seen == ["choose pbs", "pbs starts", "pbs ends", "choose direct", "direct starts", "direct ends"]


def test_a_failed_choice_restarts_the_former_watch(monkeypatch):
    seen: list[str] = []
    monkeypatch.setattr(engine_watch, "get_engine", lambda: _Engine("pbs", seen))

    def request():
        with pytest.raises(RuntimeError), engine_watch.switch():
            raise RuntimeError("database")

    async def app():
        await engine_watch.start(lambda: None)
        await asyncio.sleep(0.05)
        await asyncio.to_thread(request)
        await asyncio.sleep(0.05)
        assert engine_watch._task is not None and not engine_watch._task.done()
        engine_watch.cancel()

    asyncio.run(app())
    assert seen[:3] == ["pbs starts", "pbs ends", "pbs starts"]


def test_the_choice_and_the_end_of_the_wizard_exclude_each_other(new, session_factory, monkeypatch):
    """The end is being checked when another page changes the mode."""
    _choose(new, "direct")
    with session_factory() as db:
        store.update_settings(db, PVE)
    checking, answers = threading.Event(), []

    def slow(_settings):
        checking.set()
        time.sleep(0.3)
        return []

    monkeypatch.setattr(setup_checks, "run_all", slow)
    end = threading.Thread(target=lambda: answers.append(new.post("/api/v1/setup/complete").json()["completed"]))
    end.start()
    assert checking.wait(5)
    assert _choose(new, "pbs") == (409, "mode_final")
    end.join()
    assert answers == [True] and _progress(new)["backup_mode"] == "direct"


# --- the checks --------------------------------------------------------------------------------
class _Pve:
    version, held, host_time, down = "9.0.3", set(setup_wizard.PVE_PRIVILEGES), None, False

    def __init__(self, _settings):
        pass

    def _get(self, path):
        assert path == "version"
        if self.down:
            raise httpx.ConnectError("no route")
        return {"version": self.version}

    def permissions(self, path):
        assert path in {"/", "/vms", "/storage", "/sdn/zones"}
        return dict.fromkeys(self.held, 1)

    def node_time(self, node):
        assert node == "pve"
        return {"time": int(time.time()) if self.host_time is None else int(time.time() + self.host_time), "timezone": "UTC"}


class _Pbs:
    version, held = "4.0.1", None

    def __init__(self, _settings):
        pass

    def get_version(self):
        return {"version": self.version}

    def permissions(self, path):
        from app.services.pbs_permissions import REQUIRED_PRIVILEGES

        return {path: dict.fromkeys(REQUIRED_PRIVILEGES[path] if self.held is None else self.held, True)}


class _Agent:
    answer = {"build_id": "b1", "agent_version": "1.0", "missing_tools": []}
    error = None

    def __init__(self, **_kwargs):
        pass

    def get_version(self):
        if self.error:
            raise self.error
        return self.answer


@pytest.fixture
def systems(monkeypatch):
    pve, pbs, agent = type("Pve", (_Pve,), {}), type("Pbs", (_Pbs,), {}), type("Agent", (_Agent,), {})
    monkeypatch.setattr("app.services.proxmox_client.ProxmoxClient", pve)
    monkeypatch.setattr("app.services.pbs_client.PBSClient", pbs)
    monkeypatch.setattr("app.services.host_agent.HostAgentClient", agent)
    monkeypatch.setattr("app.services.agent_bootstrap.shipped_agent", lambda: {"build_id": "b1", "version": "1.0"})
    return pve, pbs, agent


def _checks(monkeypatch, mode, **values):
    settings = replace(Settings(), backup_mode=mode, pbs_mode="api", pve_node_name="pve", pbs_token_id="pbo@pbs!pbo", host_agent_base_url="https://h:8090", host_agent_token="t", **values)
    monkeypatch.setattr("app.services.engines.get_settings", lambda: settings)
    return {item["key"]: item for item in setup_checks.run_all(settings)}


def test_only_what_the_mode_needs_is_checked(monkeypatch, systems):
    direct, pbs = _checks(monkeypatch, "direct"), _checks(monkeypatch, "pbs")
    assert list(direct) == ["pve", "pve_rights", "agent", "agent_version", "host_tools", "clock"]
    assert list(pbs) == ["pve", "pve_rights", "agent", "agent_version", "pbs", "pbs_rights", "clock"]
    assert {item["status"] for item in (*direct.values(), *pbs.values())} == {"ok"}


def test_a_missing_privilege_is_named_with_its_command(monkeypatch, systems):
    pve, pbs, _ = systems
    pve.held = set(setup_wizard.PVE_PRIVILEGES) - {"VM.Backup", "SDN.Use"}
    pbs.held = ["Sys.Audit", "Sys.Modify", "Datastore.Audit"]
    found = _checks(monkeypatch, "pbs")
    rights = found["pve_rights"]
    assert (rights["status"], rights["code"], rights["params"]["privileges"]) == ("failed", "pve_rights_missing", "VM.Backup, SDN.Use")
    assert rights["commands"] == [{"where": "host", "command": f'pveum role modify PBO --privs "{",".join(setup_wizard.PVE_PRIVILEGES)}"'}]
    rights = found["pbs_rights"]
    assert rights["code"] == "pbs_rights_missing" and "Datastore.Allocate (/datastore)" in rights["params"]["privileges"]
    assert [item["command"] for item in rights["commands"]] == [
        "proxmox-backup-manager acl update /datastore Admin --auth-id pbo@pbs",
        "proxmox-backup-manager acl update /datastore Admin --auth-id 'pbo@pbs!pbo'",
    ]
    assert {item["where"] for item in rights["commands"]} == {"pbs"}


def test_versions_and_silence(monkeypatch, systems):
    pve, pbs, _ = systems
    pve.version, pbs.version = "7.4-3", "3.2.1"
    found = _checks(monkeypatch, "pbs")
    assert (found["pve"]["code"], found["pbs"]["code"]) == ("pve_too_old", "pbs_too_old")
    pve.down = True
    found = _checks(monkeypatch, "direct")
    assert found["pve"]["code"] == "pve_unreachable"
    assert {found[key]["status"] for key in ("pve_rights", "clock")} == {"skipped"}


@pytest.mark.parametrize("ahead, status", [(0, "ok"), (4, "ok"), (-4, "ok"), (30, "failed"), (-30, "failed")])
def test_the_clocks(monkeypatch, systems, ahead, status):
    systems[0].host_time = ahead
    clock = _checks(monkeypatch, "direct")["clock"]
    assert clock["status"] == status
    if status == "failed":
        assert clock["code"] == "clock_differs" and 28 <= clock["params"]["seconds"] <= 31


def test_the_agent(monkeypatch, systems):
    from app.services.host_agent import HostAgentError

    agent = systems[2]
    agent.answer = {"build_id": "old", "agent_version": "0.9"}  # no list of tools: an earlier agent
    found = _checks(monkeypatch, "direct")
    assert found["agent"]["status"] == "ok" and found["agent_version"]["code"] == "agent_outdated" and found["host_tools"]["status"] == "skipped"
    agent.answer = {"build_id": "b1", "missing_tools": [{"tool": "cryptsetup", "package": "cryptsetup"}, {"tool": "vma", "package": "pve-qemu-kvm"}]}
    found = _checks(monkeypatch, "direct")
    assert found["host_tools"]["params"]["tools"] == "cryptsetup, vma"
    assert found["host_tools"]["commands"] == [{"where": "host", "command": "apt-get install cryptsetup pve-qemu-kvm"}]
    for status_code, code in ((401, "agent_refused"), (None, "agent_unreachable")):
        agent.error = HostAgentError("no", stdout_log=None, stderr_log=None, command_summary=None, execution_cwd=None, return_code=None, status_code=status_code)
        assert _checks(monkeypatch, "direct")["agent"]["code"] == code
    settings = replace(Settings(), backup_mode="direct")
    assert setup_checks._agent(settings, True)[0]["code"] == "agent_missing"


def test_every_check_has_its_text_in_the_ui():
    import re
    from pathlib import Path

    source = Path(setup_checks.__file__).read_text(encoding="utf-8")
    codes = set(re.findall(r'_failed\("[a-z_]+", "([a-z_]+)"', source)) | {"agent_refused", "agent_unreachable"}
    text = (Path(__file__).resolve().parents[2] / "web/src/setup/i18n.ts").read_text(encoding="utf-8")
    for code in sorted(codes):
        assert len(re.findall(rf"\b{code}:", text)) >= 2, code
    for key in setup_checks.ORDER:
        assert len(re.findall(rf"\b{key}:", text)) >= 2, key


# --- unattended installation ---------------------------------------------------------------

SCRIPTS = Path(__file__).resolve().parents[3] / "scripts"


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
@pytest.mark.parametrize(("wanted", "line"), [("direct", ["PBO_BACKUP_MODE=direct"]), ("pbs", ["PBO_BACKUP_MODE=pbs"]), ("", []), ("zfs", None)])
def test_the_installer_hands_the_mode_over(tmp_path, wanted, line):
    script = """source ./pbo-install.sh
    openssl() { echo key; }
    PBO_ETC=etc PBO_ENV=etc/pbo.env PBO_NEW_DATABASE_URL=db
    pbo_check_backup_mode
    pbo_write_env"""
    shutil.copy(SCRIPTS / "install/pbo-install.sh", tmp_path)
    done = subprocess.run([shutil.which("bash"), "-s"], input=script.encode(), cwd=tmp_path, env={**os.environ, "PBO_BACKUP_MODE": wanted}, capture_output=True, check=False)
    if line is None:
        assert done.returncode == 1 and b"must be pbs or direct" in done.stderr and not (tmp_path / "etc").exists()
        return
    assert done.returncode == 0, done.stderr
    text = (tmp_path / "etc/pbo.env").read_text()
    assert [entry for entry in text.splitlines() if "BACKUP_MODE" in entry] == line and "AUTH_SECRET_KEY=key" in text


def test_the_community_installer_does_the_same():
    text = (SCRIPTS / "community/install/pbo-install.sh").read_text(encoding="utf-8")
    line = "${PBO_BACKUP_MODE:+PBO_BACKUP_MODE=${PBO_BACKUP_MODE}}"
    assert line in text and line in (SCRIPTS / "install/pbo-install.sh").read_text(encoding="utf-8")
