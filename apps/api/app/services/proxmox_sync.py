import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import delete, exists, or_, select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.models import AssetIgnore, VMType, VirtualMachine
from app.services.proxmox_client import ProxmoxClient

# One read at a time: an older answer never overwrites a newer one.
_sync_lock = threading.Lock()
EMPTY_PAUSE_SECONDS = 2.0


@dataclass
class ProxmoxSyncSummary:
    synced_vms_count: int
    synced_cts_count: int
    total_seen: int


def has_proxmox_inventory(db: Session) -> bool:
    statement = select(exists().where(VirtualMachine.source == "proxmox"))
    return bool(db.scalar(statement))


def list_preferred_inventory(db: Session) -> list[VirtualMachine]:
    source = "proxmox" if has_proxmox_inventory(db) else None
    """The machines that exist now (`removed_at`: deleted in Proxmox)."""
    statement = select(VirtualMachine).where(VirtualMachine.removed_at.is_(None))
    if source:
        statement = statement.where(VirtualMachine.source == source)

    return list(db.scalars(statement.order_by(VirtualMachine.name.asc())))


def sync_proxmox_inventory(
    db: Session,
    client: ProxmoxClient | None = None,
    settings: Settings | None = None,
) -> ProxmoxSyncSummary:
    current_settings = settings or get_settings()
    proxmox_client = client or ProxmoxClient(current_settings)

    node = current_settings.pve_node_name

    with _sync_lock:
        # Both kinds are read before anything is written: half an inventory
        # would announce machines as deleted.
        qemu_vms = _read_guests(db, node, VMType.VM, proxmox_client.list_qemu_vms)
        lxc_containers = _read_guests(db, node, VMType.CT, proxmox_client.list_lxc_containers)
        seen_at = datetime.utcnow()

        synced_vms_count = _upsert_inventory_rows(db=db, items=qemu_vms, vm_type=VMType.VM, node_name=node, seen_at=seen_at)
        synced_cts_count = _upsert_inventory_rows(db=db, items=lxc_containers, vm_type=VMType.CT, node_name=node, seen_at=seen_at)
        db.flush()
        seen = {str(item["vmid"]) for item in (*qemu_vms, *lxc_containers)}
        for vm in db.scalars(_known(node)):
            if vm.external_id not in seen:
                vm.removed_at = seen_at
        db.commit()

    return ProxmoxSyncSummary(
        synced_vms_count=synced_vms_count,
        synced_cts_count=synced_cts_count,
        total_seen=synced_vms_count + synced_cts_count,
    )


def _known(node: str):
    """The machines of this node believed to exist."""
    return select(VirtualMachine).where(
        VirtualMachine.source == "proxmox",
        VirtualMachine.removed_at.is_(None),
        or_(VirtualMachine.node_name.is_(None), VirtualMachine.node_name == node),
    )


def _read_guests(db: Session, node: str, vm_type: VMType, read: Callable[[str], list[dict]]) -> list[dict]:
    """The complete list, or an error. Empty while machines are known: read
    again first (Proxmox also hides the machines a token may not see)."""
    items = read(node)
    if not items and db.scalar(_known(node).where(VirtualMachine.vm_type == vm_type).limit(1)) is not None:
        time.sleep(EMPTY_PAUSE_SECONDS)
        items = read(node)
    if not all(isinstance(item, dict) and str(item.get("vmid") or "").isdigit() for item in items):
        raise RuntimeError("Proxmox gave an incomplete list of machines")
    return items


def _start_over(db: Session, vm: VirtualMachine) -> None:
    """The number now belongs to another kind of machine: nothing of the former
    one applies to it. Its copies keep their own identity ("vm/100", "ct/100")."""
    vm.critical = False
    vm.last_backup_at = None
    vm.assignments.clear()
    db.execute(delete(AssetIgnore).where(AssetIgnore.source == "proxmox", AssetIgnore.vmid == str(vm.external_id)))


def _upsert_inventory_rows(
    db: Session,
    items: list[dict],
    vm_type: VMType,
    node_name: str,
    seen_at: datetime,
) -> int:
    count = 0

    for item in items:
        external_id = str(item["vmid"])
        vm = db.scalar(
            select(VirtualMachine).where(
                VirtualMachine.source == "proxmox",
                VirtualMachine.external_id == external_id,
            )
        )

        if vm is None:
            vm = VirtualMachine(
                source="proxmox",
                external_id=external_id,
                critical=False,
            )
        elif vm.vm_type != vm_type:
            _start_over(db, vm)

        vm.removed_at = None
        vm.name = item.get("name") or f"{vm_type.value}-{external_id}"
        vm.vm_type = vm_type
        vm.size_gb = _extract_size_gb(item)
        vm.enabled = not bool(item.get("template")) and item.get("status") not in {None, "unknown"}
        vm.node_name = node_name
        vm.runtime_status = item.get("status")
        vm.last_seen_at = seen_at

        db.add(vm)
        count += 1

    return count


def _extract_size_gb(item: dict) -> int:
    maxdisk = item.get("maxdisk")
    maxmem = item.get("maxmem")

    if isinstance(maxdisk, (int, float)) and maxdisk > 0:
        return max(1, round(maxdisk / (1024**3)))

    if isinstance(maxmem, (int, float)) and maxmem > 0:
        return max(1, round(maxmem / (1024**3)))

    return 0
