from datetime import datetime
from typing import Iterable

from sqlalchemy import select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session

from app.models import AssetIgnore, VirtualMachine

AssetKey = tuple[str, str, str]
UNIQUE_KEY = ("source", "node", "vmid")


def normalize_asset_key(source: str | None, node: str | None, vmid: str | int | None) -> AssetKey:
    return ((source or "proxmox").strip(), (node or "").strip(), str(vmid or "").strip())


def asset_key_for_vm(vm: VirtualMachine) -> AssetKey:
    return normalize_asset_key(vm.source, vm.node_name, vm.external_id or vm.id)


def get_asset_ignore_map(db: Session, vms: Iterable[VirtualMachine] | None = None) -> dict[AssetKey, AssetIgnore]:
    statement = select(AssetIgnore)
    if vms is not None:
        keys = {asset_key_for_vm(vm) for vm in vms}
        if not keys:
            return {}
        ignores = list(db.scalars(statement))
        return {normalize_asset_key(item.source, item.node, item.vmid): item for item in ignores if normalize_asset_key(item.source, item.node, item.vmid) in keys}

    return {normalize_asset_key(item.source, item.node, item.vmid): item for item in db.scalars(statement)}


def is_vm_ignored(vm: VirtualMachine, ignore_map: dict[AssetKey, AssetIgnore] | None = None) -> bool:
    current_map = ignore_map or {}
    item = current_map.get(asset_key_for_vm(vm))
    return bool(item and item.ignored)


def _insert(db: Session, key: AssetKey, *, ignored: bool, reason: str | None):
    """INSERT … that can be given ON CONFLICT: two requests may write the same
    row at once (the page load alone sends three that do)."""
    dialect = postgresql if db.get_bind().dialect.name == "postgresql" else sqlite
    return dialect.insert(AssetIgnore).values(
        source=key[0], node=key[1], vmid=key[2], ignored=ignored, reason=reason, updated_at=datetime.utcnow()
    )


def add_asset_ignore_if_absent(
    db: Session, *, source: str, node: str, vmid: str, ignored: bool, reason: str | None = None
) -> None:
    """A default chosen by PBO: the row already there wins, even when it is
    recorded at this very moment (the operator's choice is never replaced)."""
    statement = _insert(db, normalize_asset_key(source, node, vmid), ignored=ignored, reason=reason)
    db.execute(statement.on_conflict_do_nothing(index_elements=UNIQUE_KEY))
    db.commit()


def upsert_asset_ignore(
    db: Session,
    *,
    source: str,
    node: str,
    vmid: str,
    ignored: bool,
    reason: str | None = None,
) -> AssetIgnore:
    """The operator's choice: always replaces what is recorded."""
    statement = _insert(db, normalize_asset_key(source, node, vmid), ignored=ignored, reason=reason)
    statement = statement.on_conflict_do_update(
        index_elements=UNIQUE_KEY,
        set_={name: statement.excluded[name] for name in ("ignored", "reason", "updated_at")},
    ).returning(AssetIgnore)
    item = db.scalars(statement, execution_options={"populate_existing": True}).one()
    db.commit()
    return item


def vm_read_payload(
    vm: VirtualMachine,
    ignore_map: dict[AssetKey, AssetIgnore] | None = None,
    external_copies: dict[int, datetime] | None = None,
    disk_copies: dict[str, list[dict]] | None = None,
) -> dict:
    item = (ignore_map or {}).get(asset_key_for_vm(vm))
    ignored = bool(item and item.ignored)
    return {
        "id": vm.id,
        "name": vm.name,
        "vm_type": vm.vm_type,
        "critical": vm.critical,
        "size_gb": vm.size_gb,
        "enabled": vm.enabled,
        "source": vm.source,
        "external_id": vm.external_id,
        "node_name": vm.node_name,
        "runtime_status": vm.runtime_status,
        "last_seen_at": vm.last_seen_at,
        "last_backup_at": vm.last_backup_at,
        "ignored": ignored,
        "ignore_reason": item.reason if ignored and item else None,
        "last_external_copy_at": (external_copies or {}).get(vm.id),
        # Phase 5f: rotation disks holding a copy (cached disk contents).
        "external_copies": (disk_copies or {}).get(_group(vm), []),
    }


def _group(vm: VirtualMachine) -> str:
    from app.services.external_copies import vm_group

    return vm_group(vm) or ""
