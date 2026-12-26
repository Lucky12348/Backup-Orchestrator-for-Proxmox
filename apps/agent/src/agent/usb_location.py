"""Physical USB location of a block device (host role), read from sysfs.

/sys/block/<dev>/device points into the device tree, e.g.

  /sys/devices/pci0000:00/0000:00:14.0/usb2/2-3/2-3:1.0/host6/target6:0:0/6:0:0:0

Walking up, the first directory holding `busnum` + `devpath` is the USB
device the disk sits behind ("2-3": bus 2, port path 3 — "2-1.4" behind a
hub). That is exactly QEMU's `host=<busnum>-<port path>` passthrough syntax,
so the app no longer has to guess the device from `/hardware/usb`, where USB
serials are often missing (QEMU disks, many USB enclosures).
"""

from __future__ import annotations

import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

SYS_ROOT = Path("/sys")
UPTIME = Path("/proc/uptime")
# A device that arrived this soon after the start of the host was already plugged in.
BOOT_SECONDS = 120.0
_DEVPATH_RE = re.compile(r"^\d+(?:\.\d+)*$")


def _read(path: Path) -> str | None:
    try:
        value = path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None
    return value or None


def _speed(value: str | None) -> float | None:
    try:
        speed = float(value) if value else None
    except ValueError:
        return None
    return speed if speed and speed > 0 else None


def _plugged_at(device: Path) -> str | None:
    """When the kernel saw this device arrive. None: it does not say, or the
    device was there when the host started (nobody plugged it since)."""
    try:
        connected = int(_read(device / "power" / "connected_duration") or "") / 1000
        uptime = float(UPTIME.read_text(encoding="ascii").split()[0])
    except (OSError, ValueError, IndexError):
        return None
    if uptime - connected < BOOT_SECONDS:
        return None
    return (datetime.now(timezone.utc) - timedelta(seconds=connected)).isoformat()


def usb_location_from_device_path(device_path: Path, *, stop_at: Path = SYS_ROOT) -> dict[str, Any] | None:
    """First USB device (busnum + devpath, not a root hub) above `device_path`."""
    for candidate in (device_path, *device_path.parents):
        if candidate == stop_at or candidate == candidate.parent:
            break
        busnum = _read(candidate / "busnum")
        devpath = _read(candidate / "devpath")
        if not busnum or not devpath or not busnum.isdigit():
            continue
        if devpath == "0" or not _DEVPATH_RE.match(devpath):  # root hub ("usbN")
            continue
        return {
            "busnum": int(busnum),
            "devpath": devpath,
            "port_id": f"{int(busnum)}-{devpath}",
            "vendor_id": _read(candidate / "idVendor"),
            "product_id": _read(candidate / "idProduct"),
            "serial": _read(candidate / "serial"),
            "manufacturer": _read(candidate / "manufacturer"),
            "product": _read(candidate / "product"),
            # Negotiated link speed, Mbit/s (480 = USB 2.0, 5000 = USB 3.0…).
            "speed_mbps": _speed(_read(candidate / "speed")),
            "plugged_at": _plugged_at(candidate),
        }
    return None


def usb_location(
    device_name: str,
    *,
    sys_root: Path = SYS_ROOT,
    udev_props: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    """USB location of /dev/<device_name>, None if it is not behind USB."""
    if not device_name or "/" in device_name:
        return None
    link = sys_root / "block" / device_name / "device"
    try:
        resolved = Path(os.path.realpath(link))
    except OSError:
        return None
    if not resolved.exists():
        return None
    location = usb_location_from_device_path(resolved, stop_at=sys_root)
    if location is None:
        return None
    location["device"] = device_name
    if udev_props and udev_props.get("ID_PATH"):
        location["id_path"] = udev_props["ID_PATH"]
    return location


def list_usb_devices(*, sys_root: Path = SYS_ROOT) -> list[dict[str, Any]]:
    """USB devices physically present on the host (sysfs), root hubs and hubs
    excluded. A disk passed through to a VM keeps its entry here (QEMU only
    claims the device): it disappears only when the disk is unplugged —
    which the block-level udev events never see during a passthrough."""
    devices: list[dict[str, Any]] = []
    base = sys_root / "bus" / "usb" / "devices"
    try:
        entries = sorted(base.iterdir())
    except OSError:
        return devices
    for entry in entries:
        busnum = _read(entry / "busnum")
        devpath = _read(entry / "devpath")
        if not busnum or not devpath or not busnum.isdigit() or devpath == "0" or not _DEVPATH_RE.match(devpath):
            continue
        if (_read(entry / "bDeviceClass") or "").lower() == "09":  # hub
            continue
        devices.append(
            {
                "port_id": f"{int(busnum)}-{devpath}",
                "vendor_id": _read(entry / "idVendor"),
                "product_id": _read(entry / "idProduct"),
                "serial": _read(entry / "serial"),
                "product": _read(entry / "product"),
            }
        )
    return devices


def usb_fingerprint_entries(*, sys_root: Path = SYS_ROOT) -> list[tuple[str | None, ...]]:
    """One entry per USB device and per block device behind USB, to compare two
    moments. The kernel gives a new `devnum` to each plug (and a new `diskseq` to
    each disk), so a disk pulled out and plugged back in between is seen too.
    Raises OSError when sysfs cannot be read."""
    entries: list[tuple[str | None, ...]] = []
    for device in (sys_root / "bus" / "usb" / "devices").iterdir():
        devnum = _read(device / "devnum")
        if devnum:  # interfaces ("2-3:1.0") have none
            entries.append(("usb", device.name, devnum, _read(device / "serial")))
    for block in (sys_root / "block").iterdir():
        if usb_location(block.name, sys_root=sys_root):
            entries.append(("block", block.name, _read(block / "diskseq"), _read(block / "size")))
    return entries
