"""What vzdump saves of a VM or a container, and what it leaves out.

Read in the configuration of the machine (`GET /nodes/{node}/{qemu|lxc}/{vmid}/config`,
VM.Audit). The rules are those of Proxmox:

* VM (qemu-server, PVE/VZDump/QemuServer.pm): every disk but the CD drives and
  those with `backup=0`. A device passed from the host is never saved;
* container (pve-container, PVE/LXC/Config.pm, `mountpoint_backup_enabled`): the
  root filesystem always; a mount point only when it is a volume with
  `backup=1`; never a folder (bind mount) nor a device of the host.

The name, the description and the tags of the machine are never read.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any

CACHE_SECONDS = 60.0
GIB = 1024**3

_VM_DISK = re.compile(r"^(?:ide|sata|scsi|virtio)\d+$")
_VM_EXTRA_DISK = re.compile(r"^(?:efidisk|tpmstate)\d+$")
_VM_DEVICE = re.compile(r"^(?:hostpci|usb)\d+$")
_CT_MOUNT = re.compile(r"^mp\d+$")
_CT_DEVICE = re.compile(r"^dev\d+$")
_SIZE = re.compile(r"^(?P<n>\d+(?:\.\d+)?)(?P<unit>[KMGT]?)$")
_UNITS = {"": 1, "K": 1024, "M": 1024**2, "G": GIB, "T": 1024 * GIB}


@dataclass
class GuestVolumes:
    """`allocated` = size given to the volumes vzdump reads, None if not said."""

    allocated: int | None = None
    # {"volume", "path", "reason"}; reasons: no_backup | bind_mount | device
    excluded: list[dict[str, str]] = field(default_factory=list)


def _options(value: Any) -> dict[str, str]:
    """`local-lvm:vm-100-disk-0,size=32G,backup=0` -> its options, "" = the volume."""
    first, *others = str(value).split(",")
    options = {"": first}
    for item in others:
        name, _, content = item.partition("=")
        options[name.strip()] = content.strip()
    for name in ("file", "volume"):  # the volume may be named
        if first.startswith(f"{name}="):
            options[""] = first.partition("=")[2]
    return options


def _off(value: str | None) -> bool:
    return value is not None and value.lower() in {"0", "no", "off", "false"}


def _on(value: str | None) -> bool:
    return value is not None and value.lower() in {"1", "yes", "on", "true"}


def _size(value: str | None) -> int:
    match = _SIZE.match(value or "")
    return int(float(match["n"]) * _UNITS[match["unit"]]) if match else 0


def _natural(key: str) -> tuple[str, int]:
    name = key.rstrip("0123456789")
    return name, int(key[len(name) :] or 0)


def read(config: dict[str, Any], *, is_vm: bool) -> GuestVolumes:
    found = GuestVolumes()
    total = 0

    def leave_out(volume: str, path: str, reason: str) -> None:
        found.excluded.append({"volume": volume[:32], "path": path[:200], "reason": reason})

    for key in sorted(config, key=_natural):
        options = _options(config[key])
        if is_vm:
            if _VM_DISK.match(key):
                if options.get("media") == "cdrom" or options[""] in {"none", "cdrom"}:
                    continue
                if _off(options.get("backup")):
                    leave_out(key, options[""], "no_backup")
                else:
                    total += _size(options.get("size"))
            elif _VM_EXTRA_DISK.match(key):
                total += _size(options.get("size"))
            elif _VM_DEVICE.match(key) and "spice" not in str(config[key]):
                leave_out(key, options.get("host") or options.get("mapping") or options[""], "device")
        elif key == "rootfs":
            total += _size(options.get("size"))
        elif _CT_MOUNT.match(key):
            inside = options.get("mp") or options[""]
            if options[""].startswith("/dev/"):
                leave_out(key, inside, "device")
            elif options[""].startswith("/"):
                leave_out(key, inside, "bind_mount")
            elif _on(options.get("backup")):
                total += _size(options.get("size"))
            else:
                leave_out(key, inside, "no_backup")
        elif _CT_DEVICE.match(key):
            leave_out(key, options.get("path") or options[""], "device")
        elif key == "lxc":  # raw lines: [["lxc.mount.entry", "/tank/media mnt/media none bind"], …]
            for item in config[key] if isinstance(config[key], list) else []:
                if isinstance(item, (list, tuple)) and len(item) == 2 and item[0] == "lxc.mount.entry":
                    fields = str(item[1]).split()
                    if len(fields) >= 2 and fields[0].startswith("/") and not fields[0].startswith(("/dev/", "/proc", "/sys")):
                        leave_out("lxc.mount.entry", f"/{fields[1].lstrip('/')}", "bind_mount")
    found.allocated = total or None
    return found


_lock = threading.Lock()
_cache: dict[tuple[str, str], tuple[float, GuestVolumes]] = {}


def reset_cache() -> None:
    with _lock:
        _cache.clear()


def of_guest(client: Any, node: str, guest: str, *, fresh: bool = False) -> GuestVolumes | None:
    """`guest` = "vm/100". None when Proxmox cannot tell. Cached one minute:
    the Disks page asks for every disk."""
    key = (node, guest)
    now = time.monotonic()
    if not fresh:
        with _lock:
            cached = _cache.get(key)
        if cached and now - cached[0] < CACHE_SECONDS:
            return cached[1]
    is_vm, vmid = guest.startswith("vm/"), guest.split("/", 1)[1]
    try:
        volumes = read(client.guest_config(node, "qemu" if is_vm else "lxc", vmid), is_vm=is_vm)
    except Exception:  # noqa: BLE001 - only information: the copy says by itself what fails
        return None
    with _lock:
        _cache[key] = (now, volumes)
    return volumes
