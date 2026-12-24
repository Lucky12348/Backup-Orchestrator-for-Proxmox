"""The whole journey of a rotation disk through the HTTP API, against the fake
PBS and a fake Proxmox host that share one USB disk: detection, approval,
passthrough, sync, retention, verification, eject, then a cancelled run and a
disk pulled out during the copy.

Only the edges are simulated (host agent, Proxmox USB list, PBS REST API):
every PBO service in between is the real one.
"""

from __future__ import annotations

from contextlib import ExitStack
from dataclasses import asdict
from datetime import datetime, timezone
from unittest.mock import patch

import httpx
import pytest

from app.core.config import Settings, set_settings_overlay_loader
from app.services import events
from app.services.external_backup_agent import REQUIRED_HOST_CAPABILITIES
from app.services.external_backup_execution import build_dedicated_datastore_name
from app.services.host_agent import HostAgentResult
from app.services.pbs_client import PBSClient
from pbs_fake import FakePBS, fake_settings, make_backend, usb_disk

ADMIN = {"username": "admin", "password": "a-long-password-1"}
AGENT = {"X-Agent-Token": "host-token"}
SERIAL = "WD-123"  # as reported; PBO stores its canonical form
STORED_SERIAL = "WD123"
PORT = "2-3"
STORE = build_dedicated_datastore_name(STORED_SERIAL)
T0 = 1_700_000_000
DAY = 86_400


def _agent_result(payload: dict) -> HostAgentResult:
    return HostAgentResult(
        ok=True, message=str(payload.get("message") or "ok"), stdout_log=None, stderr_log=None,
        command_summary=None, execution_cwd=None, return_code=0, payload=payload,
    )


class World:
    """One USB disk: on the host, in the PBS VM (passthrough) or unplugged."""

    def __init__(self) -> None:
        self.hardware = usb_disk(SERIAL, partitions=[])
        self.pbs = FakePBS(disks=[])
        self.plugged = False
        self.vm_usb: dict[str, str] = {}
        self.spun_down: list[str] = []

    @property
    def location(self) -> dict:
        return {"busnum": 2, "devpath": "3", "port_id": PORT, "device": "sdb", "vendor_id": "1058", "product_id": "2630"}

    @property
    def in_vm(self) -> bool:
        return PORT in self.vm_usb.values()

    def _sync_pbs(self) -> None:
        self.pbs.disks = [self.hardware] if self.plugged and self.in_vm else []

    # --- host agent (HostAgentClient) ---
    base_url = "https://pve:8090"

    def get_version(self) -> dict:
        return {"ok": True, "capabilities": sorted(REQUIRED_HOST_CAPABILITIES)}

    def get(self, path: str, params=None):
        assert path == "/usb/devices", path
        return _agent_result({"devices": [{"port_id": PORT}] if self.plugged else []})

    def post(self, path: str, payload: dict):
        answer: dict = {}
        if path == "/disk/usb-location":
            found = self.plugged and not self.in_vm
            answer = {"found": found, "usb_location": self.location if found else None}
        elif path == "/qemu/usb/attach":
            self.vm_usb[payload["slot"]] = payload["host"]
        elif path == "/qemu/usb/detach":
            self.vm_usb.pop(payload["slot"], None)
        elif path == "/disk/spin-down":
            self.spun_down.append(payload["disk"])
            answer = {"message": "Disk spun down."}
        elif path == "/pbs-guest/agent":
            answer = {"enabled": True, "active": True}
        elif path == "/pbs-guest/mounts/cleanup":
            answer = {"guest_agent": True, "removed": [], "live_mount": False, "remaining": []}
        elif path != "/qemu/config":
            raise AssertionError(f"unexpected host agent call {path}")
        self._sync_pbs()
        config = "".join(f"{slot}: host={host}\n" for slot, host in self.vm_usb.items())
        return _agent_result({"config": config, **answer})

    # --- Proxmox VE (ProxmoxClient) ---
    def list_usb_devices(self, node: str) -> list[dict]:
        if not self.plugged:
            return []
        return [{"busnum": 2, "usbpath": "3", "class": 0, "vendid": "1058", "prodid": "2630", "product": "Elements", "speed": "5000"}]


class Journey:
    def __init__(self, client, world: World) -> None:
        self.client, self.world = client, world

    def report(self) -> None:
        """What the host agent sends on a udev event and every 5 minutes."""
        world = self.world
        visible = world.plugged and not world.in_vm
        disk = {
            "serial_number": SERIAL, "display_name": "WD Elements", "capacity_gb": 2000, "connected": True,
            "candidate_type": "usb", "usb_location": world.location, "partitions": [],
        }
        response = self.client.post(
            "/api/v1/agent/disks/report",
            headers=AGENT,
            json={
                "hostname": "pve",
                "observed_at": datetime.now(timezone.utc).isoformat(),
                "disks": [disk] if visible else [],
                "usb_devices": [{"port_id": PORT}] if world.plugged else [],
            },
        )
        assert response.status_code == 200, response.text

    def plug(self) -> None:
        self.world.plugged = True
        self.report()

    def unplug(self) -> None:
        self.world.plugged = False
        self.world._sync_pbs()
        self.report()

    def disk(self) -> dict:
        return next(item for item in self.client.get("/api/v1/disks/preferred").json() if item["reported_serial_number"] == SERIAL)

    def backup(self, **options) -> tuple[dict, list[str]]:
        """Starts a backup; the test client returns once its background run is over."""
        response = self.client.post("/api/v1/external-backups/run", json={"disk_id": self.disk()["id"], "confirmation": True, **options})
        assert response.status_code == 200, response.text
        run = self.client.get(f"/api/v1/external-backups/runs/{response.json()['id']}").json()
        journal = self.client.get(f"/api/v1/external-backups/runs/{run['id']}/log").json()
        return run, [entry["code"] for entry in journal["entries"] if entry["code"]]

    def versions(self) -> list[int]:
        return sorted((item["backup-time"] - T0) // DAY for item in self.world.pbs.snapshots.get(STORE, []) if item["backup-id"] == "100")

    def during_copy(self, action) -> None:
        """Calls action(run_id) while the next copy runs on PBS; that copy never ends by itself."""
        pbs, original = self.world.pbs, self.world.pbs._poll

        def poll(task: dict) -> None:
            if task["worker_type"] == "syncjob" and task["status"] == "running":
                pbs._poll = original
                task["hang"] = True
                action(self.client.get("/api/v1/external-backups/runs").json()[0]["id"])
            original(task)

        pbs._poll = poll


@pytest.fixture
def journey(client, session_factory):
    world = World()
    settings = fake_settings(pbs_execution_vm_id=100, pve_node_name="pve", host_agent_base_url="https://pve:8090", host_agent_token="host-token")
    defaults = asdict(Settings())
    overrides = {key: value for key, value in asdict(settings).items() if value != defaults[key]}
    transport = httpx.MockTransport(world.pbs.handler)
    events.bus.reset()
    set_settings_overlay_loader(lambda: overrides)
    try:
        with ExitStack() as stack:
            for target, value in (
                ("app.services.host_agent._build_agent_client", lambda *a, **k: world),
                ("app.services.pbs_api_backend.PBSApiBackend", lambda current=None, **k: make_backend(world.pbs, session_factory, current or settings)),
                ("app.services.pbs_client.PBSClient", lambda current: PBSClient(current, transport=transport)),
                ("app.services.disk_handoff.ProxmoxClient", lambda current: world),
                ("app.services.disk_handoff.sleep", lambda seconds: None),
                ("app.services.external_backups.SessionLocal", session_factory),
            ):
                stack.enter_context(patch(target, value))
            assert client.post("/api/v1/setup/admin", json=ADMIN).status_code == 201
            yield Journey(client, world)
    finally:
        set_settings_overlay_loader(None)


def test_full_journey(journey):
    world, pbs = journey.world, journey.world.pbs
    for day in range(5):
        pbs.add_snapshot("main", "vm/100", T0 + day * DAY)

    # 1. Detection: a new disk is only used once approved.
    journey.plug()
    disk = journey.disk()
    assert (disk["status"], disk["trusted"]) == ("new", False)
    refused = journey.client.post("/api/v1/external-backups/run", json={"disk_id": disk["id"], "confirmation": True})
    assert (refused.status_code, refused.json()["detail"]["code"]) == (409, "disk_not_approved")
    approved = journey.client.post(f"/api/v1/disks/{disk['id']}/decision", json={"decision": "approve", "confirm_name": disk["display_name"]})
    assert approved.status_code == 200, approved.text

    # 2. First backup: passthrough, datastore, sync, retention (last 4), verification, eject.
    run, codes = journey.backup(auto_eject_after_success=True, verify_after_backup=True)
    assert run["status"] == "success", (run["message"], codes)
    assert STORE in {item["name"] for item in pbs.datastores}
    assert journey.versions() == [1, 2, 3, 4]
    assert pbs.prune_calls == [{"store": STORE, "keep-last": 4}] and pbs.gc_calls == [STORE]
    assert pbs.verify_calls and {call["store"] for call in pbs.verify_calls} == {STORE}
    order = ["cleanup_retention", "verify_ok", "auto_ejected"]
    assert [code for code in codes if code in order] == order
    assert (pbs.mount_status[STORE], world.vm_usb, world.spun_down) == ("notmounted", {}, [STORED_SERIAL])
    assert journey.disk()["status"] == "ejected"

    # 3. Ejected = not usable until unplugged and plugged back.
    refused = journey.client.post("/api/v1/external-backups/run", json={"disk_id": disk["id"], "confirmation": True})
    assert (refused.status_code, refused.json()["detail"]["code"]) == (409, "disk_ejected")
    journey.unplug()
    assert journey.disk()["status"] == "unplugged"
    journey.plug()
    assert journey.disk()["status"] == "known"

    # 4. Cancelled during the copy: PBS task stopped, disk released and usable.
    pbs.add_snapshot("main", "vm/100", T0 + 5 * DAY)
    cancelled = []
    journey.during_copy(lambda run_id: cancelled.append(journey.client.post(f"/api/v1/external-backups/runs/{run_id}/cancel").status_code))
    run, codes = journey.backup(auto_eject_after_success=True)
    assert cancelled == [202]
    assert (run["status"], run["current_step"], codes[-1]) == ("failed", "cancelled", "run_cancelled")
    assert "auto_ejected" not in codes and journey.versions() == [1, 2, 3, 4]
    assert (pbs.mount_status[STORE], world.vm_usb, pbs.sync_jobs) == ("notmounted", {}, {})
    assert not journey.disk()["verify_recommended"]

    # 5. Pulled out during the copy: the run fails at once, nothing is left on
    #    the VM, a verification is required.
    journey.during_copy(lambda run_id: journey.unplug())
    run, codes = journey.backup()
    assert (run["status"], run["current_step"]) == ("failed", "disk_pulled")
    assert codes[-1] == "disk_pulled_during_sync"
    assert (pbs.mount_status[STORE], world.vm_usb) == ("notmounted", {})
    disk = journey.disk()
    assert (disk["status"], disk["verify_recommended"]) == ("pulled", True)
    alerts = journey.client.get("/api/v1/disks/alerts").json()
    assert "verify_required" in {alert["code"] for alert in alerts}

    # 6. Plugged back: the next backup checks the disk before copying, then all is well.
    journey.plug()
    run, codes = journey.backup(auto_eject_after_success=True)
    assert run["status"] == "success", (run["message"], codes)
    assert journey.versions() == [2, 3, 4, 5]
    assert journey.disk()["status"] == "ejected" and world.vm_usb == {}
