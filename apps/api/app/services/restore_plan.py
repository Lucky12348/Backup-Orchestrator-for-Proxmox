"""BACKUP_MODE=direct: can this backup be restored there, and what will happen
(Phase 8.5). Reads only; services/direct_restore.py does the work.

The same examination serves the window (what to choose, what is refused), the
start of the run, and the last look just before Proxmox is asked to write.

Overwriting a machine: what Proxmox does (docs/DIRECT_MODE.md holds the details).

* VM (qemu-server, PVE/QemuServer.pm, `$restore_cleanup_oldconf`): each current
  disk whose slot is also in the backup is destroyed BEFORE the new ones exist;
* container (pve-container, PVE/API2/LXC.pm `create_vm`, then PVE/LXC.pm
  `destroy_lxc_container`): the new volumes are made first, then EVERY volume the
  container owns is destroyed, saved or not.

So a machine is never overwritten while one of its volumes is not in the backup.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import httpx
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import DirectCopy, DirectDisk, ExternalDisk, GuestRestore
from app.services import direct_contents, guest_volumes, vzdump
from app.services.disk_contents import guest_names
from app.services.engines.base import RestoreRequest
from app.services.proxmox_client import ProxmoxClient

logger = logging.getLogger(__name__)

MIN_VMID, MAX_VMID = 100, 999_999_999
_VMID = re.compile(r"^[1-9]\d{2,8}$")
_STORAGE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,99}$")
_VM_SLOT = re.compile(r"^(?:ide|sata|scsi|virtio|efidisk|tpmstate|unused)\d+$")
_CT_SLOT = re.compile(r"^(?:rootfs|mp\d+|unused\d+)$")
_NET = re.compile(r"^net\d+$")
_MAP = re.compile(r"^#qmdump#map:(?P<slot>[^:]+):[^:]*:(?P<storage>[^:]*):")
_LINE = re.compile(r"^(?P<key>[A-Za-z][\w.-]*):\s*(?P<value>.*)$")


def _reason(code: str, message: str, **params: Any) -> dict[str, Any]:
    return {"code": code, "message": message, **params}


# --- the machine inside a backup ------------------------------------------------------------


@dataclass
class Saved:
    """`volumes`: slot -> volume named in the configuration; `kept`: the slots
    whose data is in the backup; `created`: slot -> size Proxmox will allocate."""

    is_vm: bool
    config: dict[str, Any]
    volumes: dict[str, str] = field(default_factory=dict)
    kept: set[str] = field(default_factory=set)
    created: dict[str, int] = field(default_factory=dict)
    storages: dict[str, str] = field(default_factory=dict)  # slot -> storage it came from

    @property
    def name(self) -> str:
        return machine_name(self.config, self.is_vm, "")

    @property
    def bridges(self) -> list[str]:
        found = {guest_volumes._options(self.config[key]).get("bridge") for key in self.config if _NET.match(key)}
        return sorted(str(bridge) for bridge in found if bridge)

    @property
    def root_devices(self) -> list[str]:
        """What only root@pam may put back (PVE/QemuServer.pm, `check_mapping_access`)."""
        if not self.is_vm:
            return []
        found = []
        for key, value in self.config.items():
            options = guest_volumes._options(value)
            if re.match(r"^usb\d+$", key) and (options.get("host") or options[""]).lower() != "spice":
                found.append(key)
            elif re.match(r"^(?:hostpci|virtiofs)\d+$", key) or (re.match(r"^rng\d+$", key) and "/dev/hwrng" in str(value)):
                found.append(key)
        return sorted(found)

    @property
    def not_restored(self) -> list[dict[str, str]]:
        """Volumes the backup does not hold, folders and settings PBO's token may
        not put back."""
        return missing_from_backup(self.config, self.is_vm)

    @property
    def has_mounts(self) -> bool:
        return any(_CT_SLOT.match(slot) and volume.startswith("/") for slot, volume in slots(self.config, self.is_vm).items())


def parse_config(raw: str) -> tuple[dict[str, Any], dict[str, str]]:
    """The text of a saved configuration, in the shape of the API; and, for a VM,
    the storage of each disk in the archive. Snapshots (`[name]`) are left out."""
    config: dict[str, Any] = {}
    storages: dict[str, str] = {}
    for line in raw.splitlines():
        if line.startswith("["):
            break
        if match := _MAP.match(line):
            storages[match["slot"]] = match["storage"]
        elif match := _LINE.match(line):
            if match["key"].startswith("lxc."):
                config.setdefault("lxc", []).append([match["key"], match["value"]])
            else:
                config[match["key"]] = match["value"].strip()
    return config, storages


def read_saved(raw: str, is_vm: bool) -> Saved:
    config, mapped = parse_config(raw)
    saved = Saved(is_vm=is_vm, config=config)
    for slot, volume in slots(config, is_vm).items():
        if volume.startswith("/") or slot.startswith("unused"):
            continue
        options = guest_volumes._options(config[slot])
        in_archive = slot in mapped if is_vm else slot == "rootfs" or guest_volumes._on(options.get("backup"))
        if in_archive:
            saved.kept.add(slot)
        if in_archive or not is_vm:  # a container gets its other volumes back, empty
            saved.volumes[slot] = volume
            saved.created[slot] = guest_volumes._size(options.get("size"))
            saved.storages[slot] = mapped.get(slot) or volume.partition(":")[0]
    return saved


def slots(config: dict[str, Any], is_vm: bool) -> dict[str, str]:
    """Every volume of a configuration, unused ones included. Not the CD drives:
    Proxmox makes a cloud-init drive again."""
    found = {}
    for key, value in config.items():
        if not (_VM_SLOT if is_vm else _CT_SLOT).match(key):
            continue
        options = guest_volumes._options(value)
        if is_vm and (options.get("media") == "cdrom" or options[""] in {"none", "cdrom"}):
            continue
        found[key] = options[""]
    return found


def missing_from_backup(config: dict[str, Any], is_vm: bool) -> list[dict[str, str]]:
    """What a backup of this machine leaves out, whatever the backup."""
    found = guest_volumes.read(config, is_vm=is_vm).excluded
    for key, _value in config.get("lxc") or []:
        if key != "lxc.mount.entry":
            found.append({"volume": "lxc", "path": str(key)[:200], "reason": "custom_setting"})
    return found


def machine_name(config: dict[str, Any], is_vm: bool, vmid: str) -> str:
    """The name Proxmox shows."""
    return str(config.get("name" if is_vm else "hostname") or (f"VM {vmid}" if is_vm else f"CT{vmid}"))


# --- which backups exist -----------------------------------------------------------------------


def copies(db: Session, *, guest: str | None = None, disk_id: int | None = None) -> list[dict[str, Any]]:
    """Every backup known on every disk, plugged in or not, newest first; also of
    the machines that no longer exist."""
    from app.models import VirtualMachine

    names = guest_names(db)
    alive = {direct_contents.guest_of(vm) for vm in db.scalars(select(VirtualMachine).where(VirtualMachine.removed_at.is_(None)))}
    found = []
    query = select(ExternalDisk).join(DirectDisk, DirectDisk.disk_id == ExternalDisk.id)
    for disk in db.scalars(query if disk_id is None else query.where(ExternalDisk.id == disk_id)):
        for item in _on_disk(db, disk):
            if guest not in (None, item["guest"]):
                continue
            found.append(
                {
                    **item,
                    "disk_id": disk.id,
                    "disk_name": disk.display_name,
                    "connected": bool(disk.connected) and disk.handoff_status != "ejected",
                    "mounted": disk.direct.mounted,
                    "name": item["name"] or names.get(item["guest"]),
                    "exists": item["guest"] in alive,
                }
            )
    return sorted(found, key=lambda item: item["at"] or "", reverse=True)


def _on_disk(db: Session, disk: ExternalDisk) -> list[dict[str, Any]]:
    own = [
        {
            "copy": copy.file_name,
            "guest": copy.guest,
            "name": copy.name,
            "at": _iso(copy.started_at),
            "size_bytes": copy.size_bytes,
            "foreign": False,
            "verified": copy.verify_result if copy.verify_result != "unverified" else None,
            "verified_at": _iso(copy.verified_at) if copy.verify_result == "ok" else None,
        }
        for copy in direct_contents.own_copies(db, disk)
    ]
    cache = disk.contents_cache if isinstance(disk.contents_cache, dict) else {}
    foreign = [{**item, "name": None, "foreign": True, "verified": None, "verified_at": None} for item in cache.get("foreign") or []]
    return own + foreign


def _iso(value: datetime | None) -> str | None:
    return value.isoformat(timespec="seconds") + "Z" if value else None


def own_copy(db: Session, disk: ExternalDisk, file_name: str) -> DirectCopy | None:
    return next((copy for copy in direct_contents.own_copies(db, disk) if copy.file_name == file_name), None)


# --- the examination ------------------------------------------------------------------------------


def examine(db: Session, disk: ExternalDisk, request: RestoreRequest, *, final: bool = False) -> dict[str, Any]:
    """`reasons` empty = it can start. `final` also checks what the operator had to
    type or accept. A disk that is not mounted says less (`needs_mount`): the
    configuration of the machine is inside the backup."""
    guest = vzdump.guest_of(request.copy)
    known = next((item for item in _on_disk(db, disk) if item["copy"] == request.copy), None)
    if guest is None or known is None or disk.direct is None:
        return _answer(request, reasons=[_reason("copy_missing", "This backup is not on the disk.")])
    answer = _answer(request, guest=guest, **{key: known[key] for key in ("name", "at", "size_bytes", "foreign", "verified", "verified_at")})
    answer["name"] = answer["name"] or guest_names(db).get(guest)
    if known["verified"] in {"damaged", "read_error"}:
        answer["reasons"].append(_reason("copy_damaged", "This backup is damaged: it cannot be restored."))
    try:
        _ask_proxmox(db, disk, request, answer, final)
    except (RuntimeError, httpx.HTTPError) as exc:
        logger.warning("Restore of %s not examined (%s)", request.copy, exc)
        answer["reasons"].append(_reason("pve_unreachable", "Proxmox does not answer, or refused a question."))
    return answer


def _answer(request: RestoreRequest, **values: Any) -> dict[str, Any]:
    return {
        "copy": request.copy, "guest": None, "name": None, "at": None, "size_bytes": None, "foreign": False,
        "verified": None, "verified_at": None, "needs_mount": False, "replace": request.replace,
        "vmid": request.vmid, "next_vmid": None, "original": None, "unique": False,
        "storage": request.storage, "original_storages": [], "original_available": False,
        "storages": [], "targets": [], "not_restored": [], "onboot": False,
        "current_name": None, "snapshots": [], "missing": [], "reasons": [], "warnings": [], **values,
    }  # fmt: skip


def _ask_proxmox(db: Session, disk: ExternalDisk, request: RestoreRequest, answer: dict[str, Any], final: bool) -> None:
    client, node = ProxmoxClient(), get_settings().pve_node_name
    guest, reasons, warnings = answer["guest"], answer["reasons"], answer["warnings"]
    is_vm, source = guest.startswith("vm/"), guest.split("/", 1)[1]
    machines = {str(item.get("vmid")): item for item in client.cluster_guests()}

    if original := machines.get(source):
        answer["original"] = {
            "vmid": source,
            "name": original.get("name"),
            "running": original.get("status") == "running",
            "same_type": (original.get("type") == "qemu") == is_vm,
            "here": original.get("node") in (None, node),
        }
    if request.replace:
        answer["vmid"] = source
        if request.vmid not in (None, source):
            reasons.append(_reason("replace_other_number", "A machine is only replaced by its own backup, under the same number."))
        if answer["foreign"]:
            reasons.append(_reason("replace_foreign", "This backup was not made by PBO: it is only restored to a new number."))
    else:
        answer["next_vmid"] = client.next_vmid()
        answer["vmid"] = request.vmid or answer["next_vmid"]
        if not _VMID.match(answer["vmid"]):
            reasons.append(_reason("vmid_invalid", "The number of a machine goes from 100 to 999999999."))
        elif not client.is_vmid_free(answer["vmid"]):
            reasons.append(_reason("vmid_used", "This number is already used in Proxmox.", vmid=answer["vmid"]))
        answer["unique"] = source in machines or _has_twin(db, guest, machines)
        if answer["original"] and answer["original"]["running"]:
            warnings.append(_reason("original_running", "The original machine is running: both may use the same IP address."))

    if not (disk.direct.mounted and disk.direct.storage_enabled):
        answer["needs_mount"] = True
        _check_privileges(client, answer, None)
        return
    volume = f"{disk.direct.storage_id}:backup/{request.copy}"
    if volume not in {str(item.get("volid")) for item in client.list_backups(node, str(disk.direct.storage_id))}:
        reasons.append(_reason("copy_missing", "This backup is not on the disk."))
        return
    saved = read_saved(client.backup_config(node, volume), is_vm)
    if not saved.kept or (not is_vm and not saved.created.get("rootfs")):
        reasons.append(_reason("config_unreadable", "The configuration of the machine cannot be read in this backup."))
        return
    answer["name"] = saved.name or answer["name"]
    answer["not_restored"] = saved.not_restored
    answer["onboot"] = guest_volumes._on(str(saved.config.get("onboot") or ""))
    if answer["onboot"]:
        warnings.append(_reason("starts_at_boot", "This machine starts by itself when the Proxmox host starts."))
    _choose_storage(client, node, request, saved, answer)
    if saved.root_devices:
        reasons.append(
            _reason(
                "needs_root",
                "This VM uses devices of the host: Proxmox only lets root restore it.",
                devices=", ".join(saved.root_devices),
                command=_root_command(volume, answer),
            )
        )
    _check_privileges(client, answer, saved)
    if request.replace:
        _check_replace(db, client, node, request, saved, answer, final)


def _has_twin(db: Session, guest: str, machines: dict[str, Any]) -> bool:
    """An earlier restore of the same backup kept its MAC addresses, and that
    machine is still there."""
    query = select(GuestRestore).where(GuestRestore.guest == guest, GuestRestore.status == "done", GuestRestore.unique.is_(False))
    return any(row.vmid in machines for row in db.scalars(query))


def _root_command(volume: str, answer: dict[str, Any]) -> str:
    storage = f" --storage {answer['storage']}" if answer["storage"] else ""
    return f"qmrestore {volume} {answer['vmid']}{storage}{' --unique 1' if answer['unique'] else ''}"


# --- storages -----------------------------------------------------------------------------------------


def is_pbo_storage(item: dict[str, Any]) -> bool:
    path = str(item.get("path") or "")
    return str(item.get("storage") or "").startswith("pbo-") or path == "/mnt/pbo" or path.startswith("/mnt/pbo/")


def _choose_storage(client: ProxmoxClient, node: str, request: RestoreRequest, saved: Saved, answer: dict[str, Any]) -> None:
    """One storage for the whole machine, or the ones it came from."""
    ours = {str(item.get("storage")) for item in client.list_storages() if is_pbo_storage(item)}
    usable = {
        str(item["storage"]): item
        for item in client.node_storages(node, "images" if saved.is_vm else "rootdir")
        if item.get("active") and str(item["storage"]) not in ours and not str(item["storage"]).startswith("pbo-")
    }
    answer["storages"] = [
        {"id": name, "type": item.get("type"), "free_bytes": int(item.get("avail") or 0), "total_bytes": int(item.get("total") or 0)}
        for name, item in sorted(usable.items())
    ]
    originals = {saved.storages[slot] for slot in saved.created}
    answer["original_storages"] = sorted(originals)
    answer["original_available"] = originals <= set(usable)
    reasons = answer["reasons"]
    if request.storage is None and not answer["original_available"]:
        reasons.append(_reason("storage_needed", "The original storage no longer exists: choose another one.", storages=", ".join(sorted(originals - set(usable)))))
        return
    if request.storage is not None and request.storage not in usable:
        ours_asked = request.storage in ours or request.storage.startswith("pbo-") or not _STORAGE.match(request.storage)
        code = "storage_of_pbo" if ours_asked else "storage_unusable"
        reasons.append(_reason(code, "A machine cannot be restored on this storage.", storage=request.storage))
        return
    needed: dict[str, int] = {}
    for slot, size in saved.created.items():
        name = request.storage or saved.storages[slot]
        needed[name] = needed.get(name, 0) + size
    answer["targets"] = [{"id": name, "needed_bytes": size, "free_bytes": int(usable[name].get("avail") or 0)} for name, size in sorted(needed.items())]
    short = [target for target in answer["targets"] if target["needed_bytes"] > target["free_bytes"]]
    free = sum(target["free_bytes"] for target in answer["targets"])
    if (short and request.replace) or (answer["size_bytes"] or 0) > free:
        worst = (short or answer["targets"])[0]
        reasons.append(_reason("space_short", "Not enough room on the target storage.", storage=worst["id"], needed_bytes=worst["needed_bytes"], free_bytes=worst["free_bytes"]))
    elif short:
        # Disks that only take what is written may fit: Proxmox stops and cleans if not.
        answer["warnings"].append(_reason("space_may_be_short", "The storage has less room than the full size of the disks.", storage=short[0]["id"]))


def restore_params(saved: Saved, volume: str, vmid: str, storage: str | None, *, replace: bool, unique: bool) -> dict[str, Any]:
    """The request sent to Proxmox. `start` is never sent; `force` only to replace
    a machine: without it Proxmox refuses a number in use (`check_vmid_unused`)."""
    params: dict[str, Any] = {"vmid": vmid, **({"archive": volume} if saved.is_vm else {"ostemplate": volume, "restore": 1})}
    if unique:
        params["unique"] = 1
    if replace:
        params["force"] = 1
    if saved.is_vm:
        return {**params, **({"storage": storage} if storage else {})}
    if not needs_volume_list(saved, storage):
        return {**params, "storage": storage or next(iter(saved.storages.values()))}
    for slot, size in saved.created.items():
        options = guest_volumes._options(saved.config[slot])
        kept = [f"{key}={value}" for key, value in options.items() if key not in {"", "size", "volume"}]
        gib = f"{size / 1024**3:.6f}".rstrip("0").rstrip(".")
        params[slot] = ",".join([f"{storage or saved.storages[slot]}:{gib}", *kept])
    return params


def needs_volume_list(saved: Saved, storage: str | None) -> bool:
    """`storage` alone is not enough for a container: Proxmox then refuses the
    folders of the host for anyone but root (PVE/API2/LXC.pm), and it knows one
    storage only. Naming the volumes needs VM.Config.Disk."""
    return not saved.is_vm and (saved.has_mounts or (storage is None and len(set(saved.storages.values())) > 1))


# --- privileges ------------------------------------------------------------------------------------------


def _check_privileges(client: ProxmoxClient, answer: dict[str, Any], saved: Saved | None) -> None:
    """Asked to Proxmox before anything starts: the effective rights of the token."""
    needed: dict[str, list[str]] = {f"/vms/{answer['vmid']}": ["VM.Allocate"]}
    if saved is not None:
        if needs_volume_list(saved, answer["storage"]):
            needed[f"/vms/{answer['vmid']}"].append("VM.Config.Disk")
        for target in answer["targets"]:
            needed[f"/storage/{target['id']}"] = ["Datastore.AllocateSpace"]
        for bridge in saved.bridges:
            needed[f"/sdn/zones/localnetwork/{bridge}"] = ["SDN.Use"]
        if not saved.is_vm and not guest_volumes._on(str(saved.config.get("unprivileged") or "")):
            needed["/"] = ["Sys.Modify"]
    missing = set()
    for path, names in needed.items():
        held = client.permissions(path)
        missing |= {name for name in names if name not in held}
    if missing:
        from app.services.pve_job_runs import role_command

        answer["reasons"].append(
            _reason("pve_permission_missing", "The PBO token lacks Proxmox rights.", privileges=", ".join(sorted(missing)), command=role_command())
        )


# --- replacing a machine ----------------------------------------------------------------------------------


def _check_replace(db: Session, client: ProxmoxClient, node: str, request: RestoreRequest, saved: Saved, answer: dict[str, Any], final: bool) -> None:
    reasons, vmid = answer["reasons"], answer["vmid"]
    kind, original = "qemu" if saved.is_vm else "lxc", answer["original"]
    if original is None:
        reasons.append(_reason("replace_no_machine", "No machine has this number any more: restore it to a new number, which can be this one.", vmid=vmid))
        return
    if not original["same_type"] or not original["here"]:
        reasons.append(_reason("replace_other_machine", "The machine that has this number now is not the one of the backup.", vmid=vmid))
        return
    status, config = client.guest_status(node, kind, vmid), client.guest_config(node, kind, vmid)
    current = client.guest_current_config(node, kind, vmid)
    if status.get("status") != "stopped":
        reasons.append(_reason("machine_running", "The machine is running: stop it first."))
    if lock := config.get("lock") or current.get("lock") or status.get("lock"):
        command = f"{'qm' if saved.is_vm else 'pct'} unlock {vmid}"
        reasons.append(_reason("machine_locked", "The machine is locked by Proxmox.", lock=str(lock), command=command))
    if guest_volumes._on(str(config.get("protection") or "")) or guest_volumes._on(str(current.get("protection") or "")):
        reasons.append(_reason("machine_protected", "The machine is protected in Proxmox."))
    if (status.get("ha") or {}).get("managed"):
        reasons.append(_reason("machine_in_ha", "The machine is managed by Proxmox HA."))
    if guest_volumes._on(str(config.get("template") or "")):
        reasons.append(_reason("machine_template", "The machine is a template: other machines may depend on its disks."))

    answer["current_name"] = _name_to_type(db, config, saved, vmid, answer)
    answer["snapshots"] = client.guest_snapshots(node, kind, vmid)
    if final and request.name != answer["current_name"]:
        reasons.append(_reason("name_mismatch", "The name typed is not the name of the machine."))
    if final and set(request.snapshots) != set(answer["snapshots"]):
        reasons.append(_reason("snapshots_not_announced", "The snapshots of the machine would be lost: look at them again.", snapshots=", ".join(answer["snapshots"])))

    configs = [config, current, *(client.snapshot_config(node, kind, vmid, name) for name in answer["snapshots"])]
    answer["missing"] = _missing_volumes(db, saved, vmid, configs)
    if answer["missing"]:
        names = ", ".join(f"{item['volume']} ({item['path']})" for item in answer["missing"])
        reasons.append(_reason("volumes_missing", "The machine holds data that is not in this backup and that would be lost.", volumes=names))


def _name_to_type(db: Session, config: dict[str, Any], saved: Saved, vmid: str, answer: dict[str, Any]) -> str:
    """A restore of PBO that failed half-way leaves a machine without a name."""
    if not config.get("name" if saved.is_vm else "hostname"):
        ended = or_(GuestRestore.outcome.is_not(None), GuestRestore.status == "done")  # not the one being examined
        last = db.scalar(select(GuestRestore).where(GuestRestore.vmid == vmid, ended).order_by(GuestRestore.id.desc()).limit(1))
        if last is not None and last.outcome == "lost" and last.name:
            return last.name
    return machine_name(config, saved.is_vm, vmid)


def _missing_volumes(db: Session, saved: Saved, vmid: str, configs: list[dict[str, Any]]) -> list[dict[str, str]]:
    """The volumes of the machine that the backup does not hold: excluded from the
    backups, added since, or that cannot be recognised."""
    found: dict[tuple[str, str], dict[str, str]] = {}
    former = _former_volumes(db, saved, vmid)
    for config in configs:
        for item in missing_from_backup(config, saved.is_vm):
            # A device given to a machine holds nothing Proxmox could destroy.
            if not re.match(r"^(?:hostpci|usb|dev)\d+$", item["volume"]):
                found[item["volume"], item["path"]] = item
        for slot, volume in slots(config, saved.is_vm).items():
            if any(name == slot for name, _path in found):
                continue
            if volume.startswith("/") or slot not in saved.kept or saved.volumes[slot] not in former(slot, volume):
                found[slot, volume] = {"volume": slot, "path": volume[:200], "reason": "device" if volume.startswith("/") else "added"}
    return list(found.values())


def _former_volumes(db: Session, saved: Saved, vmid: str) -> Any:
    """A restore gives new names to the volumes: an older backup still names the
    former ones. Followed through the restores PBO made itself, nothing else."""
    target = f"{'vm' if saved.is_vm else 'ct'}/{vmid}"
    rows = [
        row
        for row in db.scalars(select(GuestRestore).where(GuestRestore.vmid == vmid, GuestRestore.status == "done").order_by(GuestRestore.id.desc()))
        if row.target == target and row.volumes
    ]

    def names(slot: str, volume: str) -> set[str]:
        known = {volume}
        for row in rows:
            before, after = row.volumes.get(slot) or (None, None)
            if after == volume and before:
                volume = before
                known.add(volume)
        return known

    return names
