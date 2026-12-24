"""A2 (Phase 8.4.1): machines deleted in Proxmox, in both modes."""

import pytest
from test_disk_guards import _disk

from app.models import AssetIgnore, VirtualMachine
from app.models.virtual_machine import VMType
from app.core.config import Settings
from app.services import proxmox_sync
from app.services.asset_ignores import upsert_asset_ignore
from app.services.disk_contents import contents_payload, store_contents
from app.services.overview import get_overview_metrics
from app.services.proxmox_client import ProxmoxClient
from app.services.proxmox_sync import list_preferred_inventory, sync_proxmox_inventory

SETTINGS = Settings(pve_node_name="pve1", pve_api_url="https://pve", pve_api_token_id="a", pve_api_token_secret="b")


class Node:
    """GET nodes/pve1/{qemu,lxc}; `answers` replaces the next ones."""

    def __init__(self, monkeypatch):
        self.qemu = [{"vmid": 100, "name": "web", "status": "running"}, {"vmid": 101, "name": "db", "status": "stopped"}]
        self.lxc = [{"vmid": 200, "name": "dns", "status": "running"}]
        self.answers: list = []
        self.calls: list[str] = []
        monkeypatch.setattr(ProxmoxClient, "_request", lambda _client, _method, path, **_kwargs: self.get(path))
        monkeypatch.setattr(proxmox_sync, "EMPTY_PAUSE_SECONDS", 0)

    def get(self, path):
        self.calls.append(path)
        answer = self.answers.pop(0) if self.answers else getattr(self, path.rsplit("/", 1)[-1])
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture
def node(monkeypatch, db, secret_key):
    node = Node(monkeypatch)
    sync_proxmox_inventory(db, settings=SETTINGS)
    return node


def _names(db) -> list[str]:
    return [vm.name for vm in list_preferred_inventory(db)]


def _row(db, vmid) -> VirtualMachine:
    return db.query(VirtualMachine).filter_by(external_id=str(vmid)).one()


def test_a_deleted_machine_leaves_the_lists_and_keeps_its_history(node, db):
    _row(db, 101).critical = True
    db.commit()
    disk = _disk(db)
    store_contents(db, disk, [{"backup-type": "vm", "backup-id": "101", "backup-time": 1_700_000_000, "size": 5}])
    assert get_overview_metrics(db).total_vms == 3
    node.qemu.pop()
    sync_proxmox_inventory(db, settings=SETTINGS)
    assert _names(db) == ["dns", "web"] and get_overview_metrics(db).total_vms == 2
    assert _row(db, 101).removed_at is not None
    assert contents_payload(db, disk)["items"][0]["name"] == "db"  # its copies stay visible

    node.qemu.append({"vmid": 101, "name": "db", "status": "running"})
    sync_proxmox_inventory(db, settings=SETTINGS)
    assert _names(db) == ["db", "dns", "web"] and _row(db, 101).removed_at is None and _row(db, 101).critical


@pytest.mark.parametrize(
    "answers",
    [
        [RuntimeError("HTTP 595: no route to host")],
        [[{"vmid": 100}], RuntimeError("HTTP 500: lxc failed")],  # half of the inventory
        [None],
        [{"data": "?"}],
        [[{"vmid": 100}, {"name": "no number"}]],
        [[{"vmid": 100}, "?"]],
        [[], RuntimeError("HTTP 595: second read failed")],
    ],
)
def test_an_error_or_a_partial_answer_marks_nothing(node, db, answers):
    node.answers = answers
    with pytest.raises(RuntimeError):
        sync_proxmox_inventory(db, settings=SETTINGS)
    db.rollback()
    assert _names(db) == ["db", "dns", "web"]


def test_an_empty_answer_is_read_twice(node, db):
    node.answers = [[]]  # the second answer is the normal one
    sync_proxmox_inventory(db, settings=SETTINGS)
    assert _names(db) == ["db", "dns", "web"]
    node.calls.clear()
    node.lxc = []
    sync_proxmox_inventory(db, settings=SETTINGS)
    assert _names(db) == ["db", "web"] and node.calls.count("nodes/pve1/lxc") == 2
    node.calls.clear()
    sync_proxmox_inventory(db, settings=SETTINGS)
    assert node.calls.count("nodes/pve1/lxc") == 1  # nothing known there: an empty answer is normal


def test_another_node_is_left_alone(node, db):
    db.add(VirtualMachine(name="elsewhere", vm_type=VMType.VM, source="proxmox", external_id="300", node_name="pve2", size_gb=1, enabled=True))
    db.commit()
    sync_proxmox_inventory(db, settings=SETTINGS)
    assert "elsewhere" in _names(db)


def test_a_number_used_again_by_another_kind_of_machine(node, db):
    disk = _disk(db)
    old = _row(db, 100)
    old.critical = True
    db.commit()
    upsert_asset_ignore(db, source="proxmox", node="pve1", vmid="100", ignored=True, reason="old choice")
    store_contents(db, disk, [{"backup-type": "vm", "backup-id": "100", "backup-time": 1_700_000_000, "size": 5}])
    node.qemu.pop(0)
    node.lxc.append({"vmid": 100, "name": "mail", "status": "running"})
    sync_proxmox_inventory(db, settings=SETTINGS)
    db.expire_all()
    new = _row(db, 100)
    assert (new.name, new.vm_type, new.critical, new.last_backup_at, new.removed_at) == ("mail", VMType.CT, False, None, None)
    assert db.query(AssetIgnore).count() == 0
    # The copy of the former VM keeps its name, also once the disk is read again.
    snapshots = [{"backup-type": kind, "backup-id": "100", "backup-time": 1_700_000_000, "size": 5} for kind in ("vm", "ct")]
    store_contents(db, disk, snapshots)
    assert {item["group"]: item["name"] for item in contents_payload(db, disk)["items"]} == {"vm/100": "web", "ct/100": "mail"}


def test_the_lists_of_the_api(client, session_factory, monkeypatch):
    from test_disk_states import ADMIN

    client.post("/api/v1/setup/admin", json=ADMIN)
    node = Node(monkeypatch)
    with session_factory() as db:
        sync_proxmox_inventory(db, settings=SETTINGS)
        node.lxc = []
        sync_proxmox_inventory(db, settings=SETTINGS)
    for path in ("/api/v1/vms", "/api/v1/integrations/proxmox/inventory"):
        assert {vm["name"] for vm in client.get(path).json()} == {"web", "db"}, path
