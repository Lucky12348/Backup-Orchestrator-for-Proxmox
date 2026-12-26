"""Backup disk kept on the Proxmox host (mode "direct", host role only).

One USB disk = GPT, one partition, optional LUKS2, ext4, mounted on
/mnt/pbo/<id>. This module describes, prepares, mounts and unmounts it.

Rules (docs/DIRECT_MODE.md):

- The disk is found by its serial number, never by /dev/sdX: the identity
  (serial, device number, size, kernel disk sequence, USB port) is read again
  right before every write. Once prepared, it is recognised by the UUID of its
  partition.
- `refusals()` lists what forbids any write, with no way around. Data on the
  disk is refused too, unless the request carries the `content_id` of exactly
  what is on the disk now.
- pbo-agent.service has PrivateTmp=yes, hence its own mount namespace: a mount
  made here would be invisible to Proxmox. PID 1 mounts and unmounts
  (systemd-mount, systemctl stop), and the result is read in the namespace of
  the host: /proc/1/mountinfo, files through /proc/1/root.
- Every step looks at the disk before acting, so a request sent again after a
  restart goes on where the previous one stopped.
- Keys only travel through the standard input of cryptsetup. They are never an
  argument, a log line, part of an error, nor written to the state file.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import signal
import stat
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

from agent import dump_files, verify_dump

logger = logging.getLogger("agent.direct_disk")

NAME_PREFIX = "pbo-"
MOUNT_ROOT = "/mnt/pbo"
MOUNT_OPTIONS = ("nodev", "nosuid", "noexec")
SYSTEM_MOUNTS = ("/", "/boot", "/boot/efi", "/usr", "/var", "/etc")
MIN_SIZE_BYTES = 1024**3
PROBE_BYTES = 1024**2
KEY_SLOT = 0
MAX_KEY_SLOTS = 8
PART_TYPE_LINUX = "0FC63DAF-8483-4772-8E79-3D69D8477DE4"
PART_TYPE_LUKS = "CA7D7CCB-63ED-4C53-861C-1742536059CC"
IGNORED_DISK_PREFIXES = ("loop", "dm-", "zd", "sr", "md", "nbd", "rbd", "ram", "zram", "fd")
STORAGE_MEMBER_TYPES = {"bcache", "ceph_bluestore", "drbd"}
# Commands each operation needs, and the Debian package that provides them.
# Checked by the wizard too (`missing_tools`).
PACKAGES = {
    "cryptsetup": "cryptsetup",
    "sfdisk": "fdisk",
    "wipefs": "util-linux",
    "mkfs.ext4": "e2fsprogs",
    "systemd-mount": "systemd",
}
LSBLK_COLUMNS = "NAME,KNAME,PATH,TYPE,SIZE,MODEL,SERIAL,RO,MAJ:MIN,FSTYPE,LABEL,UUID,PARTUUID,PARTLABEL,PKNAME"
# fstab and .mount units: how a device is named -> its lsblk column.
TAG_COLUMNS = {"UUID": "uuid", "PARTUUID": "partuuid", "LABEL": "label", "PARTLABEL": "partlabel"}
_BY_TAG = re.compile(r"^/dev/disk/by-(uuid|partuuid|label|partlabel)/(.+)$")
# A failed job in the journal of PID 1: "Job mnt.mount/start failed with result 'timeout'."
_FAILED_JOB = re.compile(r"Job (\S+)/start failed with result '(?!dependency)([\w-]+)'")
MAX_UNITS = 24
MAX_DETAIL = 1800
_SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")
_GUEST_KEYS = re.compile(r"^(?:usb|scsi|sata|ide|virtio|efidisk|tpmstate|unused|mp|dev|rootfs|lxc\.)", re.IGNORECASE)


class DirectDiskError(RuntimeError):
    """A refusal or a failure with a stable code; the app translates the code."""

    def __init__(self, code: str, message: str, **params: Any) -> None:
        super().__init__(message)
        self.error_code = code
        self.params = params


@dataclass(frozen=True)
class Volume:
    """What PBO writes on a disk: chosen by the app, stored there before any write."""

    partuuid: str
    fs_uuid: str
    luks_uuid: str | None = None

    @property
    def encrypted(self) -> bool:
        return self.luks_uuid is not None


@dataclass(frozen=True)
class Paths:
    proc: Path = Path("/proc")
    sys: Path = Path("/sys")
    dev: Path = Path("/dev")
    pve: Path = Path("/etc/pve")
    etc: Path = Path("/etc")
    state: Path = Path("/var/lib/pbo-agent/direct")

    @property
    def host_root(self) -> Path:
        """Root of the mount namespace of PID 1, the one Proxmox sees."""
        return self.proc / "1" / "root"


@dataclass
class Result:
    returncode: int
    stdout: str = ""
    stderr: str = ""


@dataclass(frozen=True)
class Identity:
    """What must not change between the checks and a write."""

    path: str
    devno: str
    size: int
    diskseq: str | None
    port: str | None


@dataclass
class Disk:
    serial: str
    node: dict[str, Any]
    usb: dict[str, Any] | None
    diskseq: str | None = None
    nodes: list[dict[str, Any]] = field(default_factory=list)

    @property
    def path(self) -> str:
        return str(self.node["path"])

    @property
    def name(self) -> str:
        return str(self.node.get("kname") or self.node.get("name"))

    @property
    def size(self) -> int:
        return int(self.node.get("size") or 0)

    @property
    def identity(self) -> Identity:
        return Identity(self.path, _devno(self.node), self.size, self.diskseq, (self.usb or {}).get("port_id"))

    def partition(self, partuuid: str) -> dict[str, Any] | None:
        return next((n for n in self.partitions if str(n.get("partuuid") or "").lower() == partuuid.lower()), None)

    @property
    def partitions(self) -> list[dict[str, Any]]:
        return [n for n in self.nodes if n.get("type") == "part"]


def _devno(node: dict[str, Any]) -> str:
    return str(node.get("maj:min") or "").strip()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _unescape(value: str) -> str:
    return value.replace("\\040", " ").replace("\\011", "\t").replace("\\012", "\n").replace("\\134", "\\")


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None


def disk_key(serial: str) -> str:
    """Name derived from the serial, safe everywhere (path, systemd unit,
    device-mapper, Proxmox storage): lowercase letters and digits only. The
    hash keeps two serials apart when their readable part is the same."""
    from agent.main import canonical_serial_number

    canonical = canonical_serial_number(serial)
    if len(canonical) < 4 or len(set(canonical)) == 1:
        raise DirectDiskError("serial_missing", "This disk has no usable serial number, PBO cannot recognise it safely.")
    readable = re.sub(r"[^a-z0-9]", "", canonical.lower())[:16]
    return readable + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:8]


def is_own_mapping(node: dict[str, Any], serial: str | None) -> bool:
    """The LUKS mapping PBO opened for the disk with this serial (disk report)."""
    try:
        return bool(serial) and node.get("type") == "crypt" and node.get("name") == NAME_PREFIX + disk_key(serial or "")
    except DirectDiskError:
        return False


def is_own_mount(path: str | None, serial: str | None) -> bool:
    try:
        return bool(serial and path) and path == f"{MOUNT_ROOT}/{disk_key(serial or '')}"
    except DirectDiskError:
        return False


def missing_tools(which: Callable[[str], str | None] = shutil.which) -> list[dict[str, str]]:
    """What the operations above and the verification need and this host lacks."""
    needed = {**PACKAGES, **verify_dump.PACKAGES}
    return [{"tool": tool, "package": package} for tool, package in needed.items() if which(tool) is None]


def _spin_down(path: str) -> dict[str, Any]:
    from agent.main import spin_down_disk_result

    return spin_down_disk_result(path)


class DirectDisks:
    def __init__(
        self,
        *,
        paths: Paths = Paths(),
        run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
        which: Callable[[str], str | None] = shutil.which,
        spin_down: Callable[[str], dict[str, Any]] = _spin_down,
        sleep: Callable[[float], None] = time.sleep,
        background: bool = True,
        min_size: int = MIN_SIZE_BYTES,
    ) -> None:
        self.paths = paths
        self._run = run
        self._which = which
        self._spin_down = spin_down
        self._sleep = sleep
        self._background = background
        self._min_size = min_size
        self._lock = threading.Lock()
        self._running: dict[str, dict[str, Any]] = {}
        self._keys = threading.local()  # keys of the operation this thread runs
        self._check: dict[str, Any] | None = None  # the verification in progress, or the last one
        self._checker: subprocess.Popen[str] | None = None

    # --- commands -----------------------------------------------------------------

    def _command(self, argv: list[str], *, stdin: str | None = None, timeout: float = 60) -> Result:
        """Runs a command. The keys of the operation only reach it through
        `stdin`; they are removed from its output all the same."""
        secrets = getattr(self._keys, "values", ())
        if any(secret in arg for secret in secrets for arg in argv):
            raise AssertionError("a key must never be a command argument")
        try:
            done = self._run(argv, input=stdin if stdin is not None else "", capture_output=True, text=True, check=False, timeout=timeout)
        except FileNotFoundError:
            package = PACKAGES.get(argv[0])
            raise DirectDiskError(
                "tool_missing",
                f"The command `{argv[0]}` is missing on the Proxmox host" + (f": apt-get install {package}" if package else "."),
                tool=argv[0],
                package=package,
            ) from None
        except subprocess.TimeoutExpired:
            # `from None`: the original exception carries the command's input.
            raise DirectDiskError("command_timeout", f"`{argv[0]}` did not finish in {int(timeout)} s.", tool=argv[0]) from None

        def scrub(text: str | None) -> str:
            value = (text or "").strip()
            for secret in secrets:
                value = value.replace(secret, "***")
            return value

        return Result(int(done.returncode), scrub(done.stdout), scrub(done.stderr))

    def _must(self, code: str, argv: list[str], **kwargs: Any) -> Result:
        result = self._command(argv, **kwargs)
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or f"exit code {result.returncode}")[:500]
            raise DirectDiskError(code, f"`{argv[0]}` failed: {detail}", tool=argv[0], detail=detail)
        return result

    def require_tools(self, *tools: str) -> None:
        for tool in tools:
            if self._which(tool) is None:
                package = PACKAGES.get(tool, tool)
                raise DirectDiskError(
                    "tool_missing",
                    f"The command `{tool}` is missing on the Proxmox host: apt-get install {package}",
                    tool=tool,
                    package=package,
                )

    # --- finding the disk ---------------------------------------------------------

    def _inventory(self) -> list[dict[str, Any]]:
        result = self._must("inventory_failed", ["lsblk", "-J", "-b", "-o", LSBLK_COLUMNS])
        return list(json.loads(result.stdout or "{}").get("blockdevices") or [])

    def _udev(self, name: str) -> dict[str, str]:
        from agent.main import load_udev_properties

        return load_udev_properties(name)

    def _usb(self, name: str) -> dict[str, Any] | None:
        from agent.usb_location import usb_location

        return usb_location(name, sys_root=self.paths.sys)

    def find(self, serial: str) -> Disk | None:
        """The one disk with this serial, None when it is not there."""
        from agent.main import canonical_serial_number

        disk_key(serial)  # refuses an unusable serial
        wanted = canonical_serial_number(serial)
        found: list[tuple[dict[str, Any], str]] = []
        vague = False
        for node in self._inventory():
            name = str(node.get("kname") or node.get("name") or "")
            if node.get("type") != "disk" or name.startswith(IGNORED_DISK_PREFIXES):
                continue
            udev = self._udev(name)
            # A disk without a serial: udev's ID_SERIAL is then its model, and
            # lsblk prints it as the serial. Every such disk would be "the same".
            real = any(udev.get(name) for name in ("ID_SERIAL_SHORT", "ID_SCSI_SERIAL", "SCSI_IDENT_SERIAL"))
            model = None if real else udev.get("ID_SERIAL")
            own = [str(value) for value in (node.get("serial"), udev.get("ID_SERIAL_SHORT")) if value and str(value).strip() and value != model]
            if any(canonical_serial_number(value) == wanted for value in own):
                found.append((node, own[0]))
            elif not own and model and canonical_serial_number(model) == wanted:
                vague = True
        if len(found) > 1:
            raise DirectDiskError(
                "serial_ambiguous",
                f"{len(found)} disks have the serial {serial}: unplug the others.",
                devices=[str(node.get("path")) for node, _ in found],
            )
        if vague:
            raise DirectDiskError("serial_missing", "This disk does not report a serial number of its own.")
        if not found:
            return None
        node, own_serial = found[0]
        name = str(node.get("kname") or node.get("name"))
        nodes = list(_flatten(node))
        for item in nodes:  # lsblk only prints PARTN since util-linux 2.39 (PVE 8 has 2.38)
            item["partn"] = _read(self.paths.sys / "class" / "block" / str(item.get("kname") or item.get("name")) / "partition")
        return Disk(
            serial=own_serial,
            node=node,
            usb=self._usb(name),
            diskseq=_read(self.paths.sys / "block" / name / "diskseq"),
            nodes=nodes,
        )

    def _present(self, serial: str) -> Disk:
        disk = self.find(serial)
        if disk is None:
            raise DirectDiskError("disk_absent", "The disk is not plugged into the Proxmox host.")
        return disk

    def _recheck(self, disk: Disk, serial: str) -> Disk:
        """Right before a write: still the same disk behind the same name?"""
        now = self._present(serial)
        if now.identity != disk.identity:
            raise DirectDiskError("disk_changed", "The disk was unplugged or replaced during the operation: nothing more is written.")
        return now

    # --- mounts, mappings, users --------------------------------------------------

    def _mountinfo(self, pid: str = "1") -> list[dict[str, Any]]:
        raw = _read(self.paths.proc / pid / "mountinfo")
        if raw is None:
            if pid == "1":
                raise DirectDiskError("host_mounts_unreadable", "/proc/1/mountinfo cannot be read: the mounts of the host are unknown.")
            return []
        mounts = []
        for line in raw.splitlines():
            left, _, right = line.partition(" - ")
            fields, tail = left.split(), right.split()
            if len(fields) < 6 or len(tail) < 2:
                continue
            mounts.append(
                {
                    "devno": fields[2],
                    "path": _unescape(fields[4]),
                    "options": fields[5].split(","),
                    "fstype": tail[0],
                    "source": _unescape(tail[1]),
                }
            )
        return mounts

    def _namespaces(self) -> Iterator[tuple[str, list[dict[str, Any]]]]:
        """Mounts of every other mount namespace (services, containers)."""
        host = _link(self.paths.proc / "1" / "ns" / "mnt")
        seen = {host}
        for pid in self._pids():
            namespace = _link(self.paths.proc / pid / "ns" / "mnt")
            if namespace is None or namespace in seen:
                continue
            seen.add(namespace)
            yield pid, self._mountinfo(pid)

    def _pids(self) -> list[str]:
        try:
            return sorted((entry.name for entry in self.paths.proc.iterdir() if entry.name.isdigit()), key=int)
        except OSError:
            return []

    def _process(self, pid: str) -> dict[str, Any]:
        return {"pid": int(pid), "name": _read(self.paths.proc / pid / "comm") or "?"}

    def _processes_on(self, matches: Callable[[os.stat_result], bool]) -> list[dict[str, Any]]:
        """Processes with a file, directory or program that `matches`."""
        found = []
        own = str(os.getpid())
        for pid in self._pids():
            if pid == own:
                continue
            base = self.paths.proc / pid
            try:
                descriptors = [base / "fd" / name for name in os.listdir(base / "fd")]
            except OSError:
                descriptors = []
            for link in (base / "cwd", base / "root", base / "exe", *descriptors):
                try:
                    if matches(os.stat(link)):
                        found.append(self._process(pid))
                        break
                except OSError:
                    continue
        return found[:20]

    def _opened_by(self, disk: Disk) -> list[dict[str, Any]]:
        """Processes that have the disk itself open (a VM, dd…)."""
        numbers = {_devno(node) for node in disk.nodes}

        def on_device(info: os.stat_result) -> bool:
            return stat.S_ISBLK(info.st_mode) and f"{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}" in numbers

        users: list[dict[str, Any]] = []
        for attempt in range(3):  # udev and smartd open a disk for an instant
            users = self._processes_on(on_device)
            if not users or attempt == 2:
                break
            self._sleep(1)
        return users

    def _mapping(self, name: str) -> dict[str, Any] | None:
        """The device-mapper volume `name`: its number and the device under it."""
        base = self.paths.sys / "class" / "block"
        try:
            entries = sorted(entry for entry in base.iterdir() if entry.name.startswith("dm-"))
        except OSError:
            return None
        for entry in entries:
            if _read(entry / "dm" / "name") != name:
                continue
            under = []
            try:
                under = [value for link in (entry / "slaves").iterdir() if (value := _read(link / "dev"))]
            except OSError:
                pass
            return {"devno": _read(entry / "dev"), "under": under}
        return None

    def _gone(self, devno: str | None) -> bool:
        """The kernel no longer has the device behind this number."""
        return not devno or not (self.paths.sys / "dev" / "block" / devno).exists()

    def _layers(self, key: str) -> list[dict[str, Any]]:
        path = f"{MOUNT_ROOT}/{key}"
        return [mount for mount in self._mountinfo() if mount["path"] == path]

    def _dead(self, key: str) -> bool:
        """Mounted or unlocked, but the disk is gone (pulled out)."""
        mapping = self._mapping(NAME_PREFIX + key)
        if mapping is not None and not [number for number in mapping["under"] if not self._gone(number)]:
            return True
        return any(self._gone(layer["devno"]) for layer in self._layers(key))

    # --- refusals -----------------------------------------------------------------

    def refusals(self, disk: Disk) -> list[dict[str, Any]]:
        """Everything that forbids writing to this disk. No confirmation lifts them."""
        found: list[dict[str, Any]] = []

        def refuse(code: str, message: str, **params: Any) -> None:
            found.append({"code": code, "message": message, "params": params})

        numbers = {_devno(node) for node in disk.nodes}
        devices = {str(node.get("path")) for node in disk.nodes}

        if disk.usb is None:
            refuse("not_usb", "This disk is not connected over USB.")
        if _truthy(disk.node.get("ro")):
            refuse("read_only", "This disk is write-protected.")
        if disk.size < self._min_size:
            refuse("too_small", "This disk is too small.", size_bytes=disk.size)

        def ours(mount: dict[str, Any]) -> bool:
            return mount["devno"] in numbers or os.path.realpath(mount["source"]) in devices or mount["source"] in devices

        mounts = [mount for mount in self._mountinfo() if ours(mount)]
        paths = sorted({mount["path"] for mount in mounts})
        if any(path in SYSTEM_MOUNTS for path in paths) or self._boots_the_host(disk):
            refuse("system_disk", "This disk belongs to the system of the Proxmox host.")
        elif paths:
            refuse("mounted", f"This disk is mounted on the Proxmox host: {', '.join(paths)}.", paths=paths)
        else:
            for pid, others in self._namespaces():
                inside = sorted({mount["path"] for mount in others if ours(mount)})
                if inside:
                    refuse("mounted", "This disk is mounted inside a service or a container.", paths=inside, process=self._process(pid))
                    break
        configured = self._configured_on_host(disk)
        if configured:
            refuse("configured_mount", f"This disk is declared in {configured}.", file=configured)

        types = {str(node.get("fstype")) for node in disk.nodes if node.get("fstype")}
        types |= {str(item.get("type")) for item in self._signatures(disk)}
        members = sorted(kind for kind in types if kind.endswith("_member") or kind in STORAGE_MEMBER_TYPES)
        if members:
            refuse("storage_member", f"This disk belongs to an LVM, ZFS or RAID volume ({', '.join(members)}).", types=members)
        swaps = (_read(self.paths.proc / "swaps") or "").splitlines()[1:]
        if "swap" in types or any(line.split()[0] in devices for line in swaps if line.split()):
            refuse("swap", "This disk holds swap space.")

        holders = sorted({name for node in disk.nodes for name in self._holders(str(node.get("kname") or node.get("name")))})
        if holders:
            refuse("in_use", f"This disk is used by another volume ({', '.join(holders)}).", holders=holders)

        guests = self._guests(disk)
        if guests is None:
            refuse("guests_unknown", "The configuration of the VMs and containers cannot be read (/etc/pve).")
        elif guests:
            names = ", ".join(f"{guest['type']} {guest['vmid']}" for guest in guests)
            refuse("passed_to_guest", f"This disk is passed to {names}.", guests=guests)
        users = self._opened_by(disk)
        if users:
            names = ", ".join(f"{user['name']} ({user['pid']})" for user in users)
            refuse("in_use", f"This disk is open in {names}.", processes=users)
        return found

    def _holders(self, name: str) -> list[str]:
        base = self.paths.sys / "class" / "block"
        try:
            return [_read(base / holder.name / "dm" / "name") or holder.name for holder in (base / name / "holders").iterdir()]
        except OSError:
            return []

    def _boots_the_host(self, disk: Disk) -> bool:
        """An EFI partition kept in sync by proxmox-boot-tool, mounted only during updates."""
        listed = (_read(self.paths.etc / "kernel" / "proxmox-boot-uuids") or "").lower().split()
        return any(str(node.get("uuid") or "").lower() in listed for node in disk.nodes if node.get("uuid"))

    def _configured_on_host(self, disk: Disk) -> str | None:
        """fstab or a .mount unit (Proxmox "Directory" disks) names this disk, mounted or not."""
        files = [self.paths.etc / "fstab"]
        try:
            files += sorted((self.paths.etc / "systemd" / "system").glob("*.mount"))
        except OSError:
            pass
        for path in files:
            text = _read(path) or ""
            sources = _unit_sources(text) if path.suffix == ".mount" else _fstab_sources(text)
            if any(_names_disk(source, disk) for source in sources):
                return f"/etc/{path.relative_to(self.paths.etc).as_posix()}"
        return None

    def _guests(self, disk: Disk) -> list[dict[str, Any]] | None:
        """VMs and containers of this node whose configuration names the disk.
        None: /etc/pve cannot be read, so nobody can tell."""
        guests = []
        for kind, folder in (("VM", "qemu-server"), ("CT", "lxc")):
            directory = self.paths.pve / folder
            if not directory.is_dir():
                return None
            for path in sorted(directory.glob("*.conf")):
                text = _read(path)
                if text is None:
                    return None
                if self._config_uses(text, disk):
                    guests.append({"type": kind, "vmid": path.stem})
        return guests

    def _config_uses(self, text: str, disk: Disk) -> bool:
        devices = {str(node.get("path")) for node in disk.nodes}
        numbers = {_devno(node) for node in disk.nodes}
        usb = disk.usb or {}
        ids = {str(usb.get("port_id") or "").lower(), f"{usb.get('vendor_id')}:{usb.get('product_id')}".lower()} - {"", "none:none"}
        in_snapshot = False
        for raw in text.splitlines():
            line = raw.strip()
            if line.startswith("["):
                in_snapshot = line.lower() != "[pending]"
                continue
            if in_snapshot or line.startswith("#") or not _GUEST_KEYS.match(line):
                continue
            key, _, value = line.partition(":")
            for token in re.findall(r"/dev/[^\s,;=]+", value):
                if token in devices or os.path.realpath(token) in devices:
                    return True
            if key.lower().startswith("lxc.") and any(re.search(rf"\bb\s+{re.escape(n)}\b", value) for n in numbers if n):
                return True
            if key.lower().startswith("usb"):
                options = dict(part.strip().partition("=")[::2] for part in value.split(","))
                host = (options.get("host") or value.split(",")[0]).strip().lower()
                if _usb_id(host) in {_usb_id(item) for item in ids}:
                    return True
                if options.get("mapping") and self._mapping_uses(options["mapping"].strip(), ids):
                    return True
        return False

    def _mapping_uses(self, name: str, ids: set[str]) -> bool:
        """Datacenter > Resource mappings: /etc/pve/mapping/usb.cfg."""
        current = None
        for raw in (_read(self.paths.pve / "mapping" / "usb.cfg") or "").splitlines():
            if raw and not raw[0].isspace():
                current = raw.partition(":")[2].strip() or raw.strip()
            elif current == name and raw.strip().startswith("map"):
                values = dict(part.strip().partition("=")[::2] for part in raw.strip()[3:].split(","))
                if {_usb_id(values.get("id", "").lower()), values.get("path", "").lower()} & {_usb_id(item) for item in ids}:
                    return True
        return False

    # --- what is on the disk ------------------------------------------------------

    def _signatures(self, disk: Disk) -> list[dict[str, Any]]:
        """Every signature of the disk and its partitions (lsblk shows one at most)."""
        found = []
        for node in [disk.node, *disk.partitions]:
            result = self._must("content_unreadable", ["wipefs", "--no-act", "--json", str(node["path"])])
            for item in (json.loads(result.stdout) if result.stdout else {}).get("signatures") or []:
                found.append({**item, "part": node.get("partn") if node is not disk.node else None})
        return found

    def _blank(self, disk: Disk) -> bool:
        """No signature is not "empty": look at both ends of the disk."""
        try:
            with open(disk.path, "rb") as device:
                if device.read(PROBE_BYTES).strip(b"\0"):
                    return False
                device.seek(max(0, disk.size - PROBE_BYTES))
                return not device.read(PROBE_BYTES).strip(b"\0")
        except OSError as exc:
            raise DirectDiskError("content_unreadable", f"The disk cannot be read: {exc.strerror or exc}.") from None

    def _root_names(self, device: str, folder: str = "/") -> list[str]:
        """Names in a folder of an ext filesystem, read without mounting it."""
        result = self._command(["debugfs", "-c", "-R", f"ls -p {folder}", device], timeout=60)
        return [parts[5] for line in result.stdout.splitlines() if len(parts := line.split("/")) >= 7]

    def _is_pbs_datastore(self, node: dict[str, Any]) -> bool:
        if node.get("fstype") not in {"ext2", "ext3", "ext4"} or self._which("debugfs") is None:
            return False
        try:
            names = self._root_names(str(node["path"]))
            if ".chunks" in names:
                return True
            folders = [name for name in names if _SAFE_NAME.match(name) and name != "lost+found"][:20]
            return any(".chunks" in self._root_names(str(node["path"]), f"/{name}") for name in folders)
        except DirectDiskError:
            return False

    def content(self, disk: Disk) -> dict[str, Any]:
        """What erasing the disk would destroy. `content_id` names exactly this
        content: it is what a request must carry to be allowed to erase it."""
        items: list[dict[str, Any]] = []
        signatures = self._signatures(disk)
        for node in [disk.node, *disk.partitions]:
            is_disk = node is disk.node
            own = [s for s in signatures if s.get("part") == (None if is_disk else node.get("partn"))]
            if is_disk and not own:
                continue
            label = str(node.get("label") or node.get("partlabel") or "") or None
            kind = "partition"
            if str(node.get("partlabel") or "").startswith(NAME_PREFIX):
                kind = "pbo_disk"
            elif self._is_pbs_datastore(node):
                kind = "pbs_datastore"
            elif node.get("fstype") == "crypto_LUKS":
                kind = "encrypted"
            elif is_disk:
                kind = "partition_table" if disk.partitions or not node.get("fstype") else "filesystem"
            items.append(
                {
                    "kind": kind,
                    "part": None if is_disk else node.get("partn"),
                    "type": node.get("fstype") or next((s.get("type") for s in own), None),
                    "label": label,
                    "size_bytes": int(node.get("size") or 0),
                }
            )
        if not items and not self._blank(disk):
            items.append({"kind": "unknown", "part": None, "type": None, "label": None, "size_bytes": disk.size})
        fingerprint = json.dumps(
            [
                disk_key(disk.serial),
                disk.size,
                sorted([str(s.get("part")), str(s.get("offset")), str(s.get("type")), str(s.get("uuid"))] for s in signatures),
                sorted([str(n.get("partuuid")), str(n.get("size"))] for n in disk.partitions),
                [item["kind"] for item in items],
            ]
        )
        # The partition table alone says nothing more once its partitions are listed.
        shown = [item for item in items if item["kind"] != "partition_table"] if disk.partitions else items
        return {
            "empty": not items,
            "items": shown[:32],
            "pbs_datastore": any(item["kind"] == "pbs_datastore" for item in items),
            "content_id": hashlib.sha256(fingerprint.encode("utf-8")).hexdigest(),
        }

    # --- state --------------------------------------------------------------------

    def state(self, serial: str, volume: Volume | None = None, *, describe: bool = False) -> dict[str, Any]:
        """Read only. `describe` adds the refusals and the content of the disk."""
        key = disk_key(serial)
        disk = self.find(serial)
        layers = self._layers(key)
        mapping = self._mapping(NAME_PREFIX + key)
        dead = self._dead(key)
        part = disk.partition(volume.partuuid) if disk and volume else None
        payload: dict[str, Any] = {
            "ok": True,
            "id": key,
            "mount_path": f"{MOUNT_ROOT}/{key}",
            "storage_id": NAME_PREFIX + key,
            "present": disk is not None,
            "device": disk.path if disk else None,
            "size_bytes": disk.size if disk else None,
            "volume_found": part is not None,
            "unlocked": mapping is not None and not dead,
            "mounted": bool(layers) and not dead,
            "dead": dead,
            "options": layers[-1]["options"] if layers else [],
            "usage": self._usage(key) if layers and not dead else None,
            "cryptsetup": self._which("cryptsetup") is not None,
            "operation": self.operation(key),
        }
        if describe and disk is not None:
            payload["refusals"] = self.refusals(disk)
            payload["content"] = None if payload["refusals"] else self.content(disk)
        return payload

    def _usage(self, key: str) -> dict[str, int] | None:
        try:
            usage = os.statvfs(self._on_host(f"{MOUNT_ROOT}/{key}"))
        except (OSError, AttributeError):
            return None
        total = usage.f_blocks * usage.f_frsize
        return {
            "total_bytes": total,
            "used_bytes": total - usage.f_bfree * usage.f_frsize,
            "free_bytes": usage.f_bavail * usage.f_frsize,
        }

    def _on_host(self, path: str) -> Path:
        return self.paths.host_root / path.lstrip("/")

    # --- operations ---------------------------------------------------------------

    def operation(self, key: str) -> dict[str, Any] | None:
        with self._lock:
            current = self._running.get(key)
            if current is not None:
                return dict(current)
        try:
            stored = json.loads((self.paths.state / f"{key}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if stored.get("status") == "running":  # the agent or the host restarted
            stored["status"] = "interrupted"
        return stored

    def _save(self, key: str, operation: dict[str, Any]) -> None:
        self.paths.state.mkdir(parents=True, exist_ok=True, mode=0o700)
        target = self.paths.state / f"{key}.json"
        temporary = target.with_suffix(".tmp")
        temporary.write_text(json.dumps(operation), encoding="utf-8")
        os.replace(temporary, target)

    def _start(
        self, kind: str, serial: str, work: Callable[[Callable[[str], None]], dict[str, Any] | None], keys: tuple[str | None, ...] = ()
    ) -> dict[str, Any]:
        """One operation at a time per disk; the app follows it with `state`."""
        key = disk_key(serial)
        operation: dict[str, Any] = {"kind": kind, "status": "running", "step": "check", "started_at": _now()}
        with self._lock:
            current = self._running.get(key)
            if current is not None:
                raise DirectDiskError("disk_busy", "Another operation is running on this disk.", kind=current["kind"], step=current["step"])
            self._running[key] = operation

        def step(name: str) -> None:
            with self._lock:
                operation["step"] = name
                snapshot = dict(operation)
            self._save(key, snapshot)
            logger.info("Direct disk %s: %s, step %s", key, kind, name)

        def body() -> None:
            final: dict[str, Any]
            self._keys.values = tuple(value for value in keys if value)
            try:
                final = {"status": "done", "result": work(step) or {}}
            except DirectDiskError as exc:
                logger.warning("Direct disk %s: %s failed (%s): %s", key, kind, exc.error_code, exc)
                final = {"status": "failed", "error_code": exc.error_code, "message": str(exc), "params": exc.params}
            except Exception as exc:  # noqa: BLE001 - only the type: the text of an unexpected error is not known to be safe
                logger.error("Direct disk %s: %s failed (%s)", key, kind, type(exc).__name__)
                final = {"status": "failed", "error_code": "unexpected", "message": f"Unexpected error ({type(exc).__name__}).", "params": {}}
            finally:
                self._keys.values = ()
            with self._lock:
                operation.update(final, finished_at=_now())
                snapshot = dict(operation)
            try:
                self._save(key, snapshot)
            finally:
                with self._lock:
                    self._running.pop(key, None)

        try:
            self._save(key, dict(operation))
        except OSError as exc:
            with self._lock:
                self._running.pop(key, None)
            raise DirectDiskError("state_unwritable", f"The agent cannot write {self.paths.state}: {exc.strerror}.") from None
        if self._background:
            threading.Thread(target=body, name=f"direct-{kind}", daemon=True).start()
        else:
            body()
        return {"ok": True, "id": key, "operation": self.operation(key)}

    # --- preparation --------------------------------------------------------------

    def prepare(
        self,
        serial: str,
        volume: Volume,
        *,
        key: str | None = None,
        recovery_key: str | None = None,
        erase: str | None = None,
    ) -> dict[str, Any]:
        """Refusals are answered at once; the writes run in the background."""
        if volume.encrypted and not key:
            raise DirectDiskError("key_missing", "Encryption needs a key.")
        self.require_tools("sfdisk", "wipefs", "mkfs.ext4", *(("cryptsetup",) if volume.encrypted else ()))
        self._check_writable(serial, volume, erase)
        return self._start("prepare", serial, lambda step: self._prepare(serial, volume, key, recovery_key, erase, step), (key, recovery_key))

    def _check_writable(self, serial: str, volume: Volume, erase: str | None) -> tuple[Disk, bool]:
        """(disk, resume). `resume`: it already carries this very preparation."""
        disk = self._present(serial)
        key = disk_key(serial)
        resume = self._progress(disk, volume) is not None
        if resume and self._layers(key):
            return disk, True  # finished and in use: nothing is left to write
        refused = self.refusals(disk)
        if resume:  # interrupted while its own encrypted volume was open
            refused = [item for item in refused if item["params"].get("holders") != [NAME_PREFIX + key]]
        if refused:
            first = refused[0]
            raise DirectDiskError(first["code"], first["message"], **first["params"])
        if resume:
            return disk, True
        content = self.content(disk)
        if not content["empty"]:
            if erase is None:
                raise DirectDiskError("disk_has_data", "This disk is not empty.", content=content)
            if erase != content["content_id"]:
                raise DirectDiskError("content_changed", "The content of the disk is not what was confirmed: look at it again.", content=content)
        return disk, False

    def _progress(self, disk: Disk, volume: Volume) -> str | None:
        """How far this preparation went, read on the disk: None (not started),
        "partitioned", "encrypted" or "formatted". A partition of ours that now
        holds something else (formatted on another computer) counts as None."""
        part = disk.partition(volume.partuuid)
        if part is None or len(disk.partitions) != 1:
            return None
        kind, uuid = self._probe(str(part["path"]))
        if kind is None:
            return "partitioned"
        if volume.encrypted:
            return "encrypted" if kind == "crypto_LUKS" and uuid == str(volume.luks_uuid).lower() else None
        return "formatted" if kind == "ext4" and uuid == volume.fs_uuid.lower() else None

    def _probe(self, device: str) -> tuple[str | None, str | None]:
        """(type, uuid) read on the device itself, not in the udev database."""
        result = self._command(["blkid", "-p", "-o", "export", "-s", "TYPE", "-s", "UUID", device])
        if result.returncode == 2 and not result.stderr:  # nothing found
            return None, None
        if result.returncode != 0:
            raise DirectDiskError("content_unreadable", f"The content of {device} cannot be identified: {result.stderr[:300]}")
        values = dict(line.partition("=")[::2] for line in result.stdout.splitlines())
        return values.get("TYPE"), (values.get("UUID") or "").lower() or None

    def _prepare(
        self, serial: str, volume: Volume, key: str | None, recovery_key: str | None, erase: str | None, step: Callable[[str], None]
    ) -> dict[str, Any]:
        name = disk_key(serial)
        if self._dead(name):
            self._drop_dead(name, needed=True)
        disk, resume = self._check_writable(serial, volume, erase)
        if not resume:
            step("wipe")
            for node in reversed(disk.partitions):
                self._recheck(disk, serial)
                self._must("wipe_failed", ["wipefs", "--all", "--force", str(node["path"])])
            self._recheck(disk, serial)
            self._must("wipe_failed", ["wipefs", "--all", "--force", disk.path])
            step("partition")
            self._recheck(disk, serial)
            kind = PART_TYPE_LUKS if volume.encrypted else PART_TYPE_LINUX
            # No start sector: sfdisk aligns it on what the disk reports.
            script = f"label: gpt\ntype={kind}, uuid={volume.partuuid}, name={NAME_PREFIX}{name}\n"
            self._must(
                "partition_failed",
                ["sfdisk", "--quiet", "--wipe", "always", "--wipe-partitions", "always", disk.path],
                stdin=script,
                timeout=120,
            )
        partition = self._wait_partition(serial, volume.partuuid)
        target = partition
        recovery_set = False
        if volume.encrypted:
            assert key is not None
            step("encrypt")
            self._encrypt(serial, volume, partition, key)
            if recovery_key:
                step("recovery_key")
                self._set_recovery_key(partition, key, recovery_key)
            recovery_set = len(self._key_slots(partition)) > 1
            target = self._open(serial, volume, key)
        step("format")
        kind, uuid = self._probe(target)
        if kind is None:
            self._same_partition(serial, volume, partition)
            self._must(
                "format_failed",
                ["mkfs.ext4", "-F", "-q", "-m", "0", "-T", "largefile", "-U", volume.fs_uuid, "-L", f"{NAME_PREFIX}{name[:12]}", target],
                timeout=3600,
            )
            kind, uuid = self._probe(target)
        if kind != "ext4" or uuid != volume.fs_uuid.lower():
            raise DirectDiskError("filesystem_mismatch", "The filesystem on the disk is not the one PBO created.")
        if volume.encrypted and not self._layers(name):
            self._close(name)
        return {"recovery_set": recovery_set}

    def _wait_partition(self, serial: str, partuuid: str) -> str:
        """The device of the partition, once udev and the kernel agree on it."""
        for attempt in range(20):
            self._command(["udevadm", "settle", "--timeout=10"])
            part = self._present(serial).partition(partuuid)
            if part is not None:
                return str(part["path"])
            self._sleep(0.5)
        raise DirectDiskError("partition_failed", "The new partition did not appear.")

    def _same_partition(self, serial: str, volume: Volume, path: str) -> None:
        part = self._present(serial).partition(volume.partuuid)
        if part is None or str(part["path"]) != path:
            raise DirectDiskError("disk_changed", "The disk was unplugged or replaced during the operation: nothing more is written.")

    # --- LUKS ---------------------------------------------------------------------

    def _opens(self, device: str, key: str, *slot: str) -> bool:
        result = self._command(
            ["cryptsetup", "open", "--test-passphrase", "--type", "luks2", *slot, "--key-file", "-", device], stdin=key, timeout=180
        )
        if result.returncode not in (0, 2):  # 2: no key slot with this key
            raise DirectDiskError("unlock_failed", f"cryptsetup failed: {result.stderr[:300]}")
        return result.returncode == 0

    def _key_slots(self, device: str) -> list[int]:
        result = self._must("luks_unreadable", ["cryptsetup", "luksDump", "--dump-json-metadata", device])
        return sorted(int(slot) for slot in (json.loads(result.stdout).get("keyslots") or {}))

    def _encrypt(self, serial: str, volume: Volume, device: str, key: str) -> None:
        kind, _uuid = self._probe(device)
        if kind == "crypto_LUKS":
            if self._opens(device, key):
                return
            if self._key_slots(device):
                raise DirectDiskError("key_rejected", "The key PBO holds does not open this disk.")
            # Header written, interrupted before its first key: nothing can be in it.
        self._same_partition(serial, volume, device)
        self._must(
            "encrypt_failed",
            [
                "cryptsetup", "luksFormat", "--batch-mode", "--type", "luks2", "--uuid", str(volume.luks_uuid),
                "--cipher", "aes-xts-plain64", "--key-size", "512", "--pbkdf", "argon2id", "--pbkdf-memory", "262144",
                "--key-slot", str(KEY_SLOT), "--key-file", "-", device,
            ],
            stdin=key, timeout=300,
        )  # fmt: skip

    def _set_recovery_key(self, device: str, key: str, recovery_key: str) -> None:
        """Adds the new key, checks it opens the disk, and only then removes the previous one."""
        slots = self._key_slots(device)
        keep = next((slot for slot in slots if slot != KEY_SLOT and self._opens(device, recovery_key, "--key-slot", str(slot))), None)
        if keep is None:
            keep = next((slot for slot in range(MAX_KEY_SLOTS) if slot != KEY_SLOT and slot not in slots), None)
            if keep is None:
                raise DirectDiskError("no_key_slot", "The disk has no free key slot left.")
            # Without --key-file and without a terminal, cryptsetup reads one
            # line per question: the existing key, then the new one.
            self._must(
                "recovery_key_failed",
                ["cryptsetup", "luksAddKey", "--batch-mode", "--pbkdf", "argon2id", "--pbkdf-memory", "262144", "--key-slot", str(keep), device],
                stdin=f"{key}\n{recovery_key}\n", timeout=300,
            )  # fmt: skip
            if not self._opens(device, recovery_key, "--key-slot", str(keep)):
                raise DirectDiskError("recovery_key_failed", "The new recovery key does not open the disk: the previous one is kept.")
        for slot in slots:
            if slot not in (KEY_SLOT, keep):
                self._must(
                    "recovery_key_failed",
                    ["cryptsetup", "luksKillSlot", "--batch-mode", "--key-file", "-", device, str(slot)],
                    stdin=key, timeout=180,
                )  # fmt: skip

    def replace_recovery_key(self, serial: str, volume: Volume, *, key: str, recovery_key: str) -> dict[str, Any]:
        if not volume.encrypted:
            raise DirectDiskError("not_encrypted", "This disk is not encrypted.")
        self.require_tools("cryptsetup")

        def work(step: Callable[[str], None]) -> dict[str, Any]:
            device = self._own_partition(serial, volume)
            step("recovery_key")
            self._set_recovery_key(device, key, recovery_key)
            return {"recovery_set": True}

        return self._start("recovery_key", serial, work, (key, recovery_key))

    def _own_partition(self, serial: str, volume: Volume) -> str:
        part = self._present(serial).partition(volume.partuuid)
        if part is None:
            raise DirectDiskError("volume_missing", "The partition PBO prepared is not on this disk any more.")
        return str(part["path"])

    def _open(self, serial: str, volume: Volume, key: str) -> str:
        name = NAME_PREFIX + disk_key(serial)
        device = self._own_partition(serial, volume)
        target = str((self.paths.dev / "mapper" / name).as_posix())
        mapping = self._mapping(name)
        if mapping is not None:
            part = self._present(serial).partition(volume.partuuid)
            if part is None or _devno(part) not in mapping["under"]:
                raise DirectDiskError("mapping_conflict", f"The name {name} is already used by another volume.")
            return target
        kind, uuid = self._probe(device)
        if kind != "crypto_LUKS" or uuid != str(volume.luks_uuid).lower():
            raise DirectDiskError("volume_missing", "The encrypted volume PBO created is not on this disk any more.")
        result = self._command(
            ["cryptsetup", "open", "--type", "luks2", "--key-file", "-", device, name], stdin=key, timeout=180
        )
        if result.returncode == 2:
            raise DirectDiskError("key_rejected", "The key PBO holds does not open this disk.")
        if result.returncode != 0:
            raise DirectDiskError("unlock_failed", f"cryptsetup failed: {result.stderr[:300]}")
        self._command(["udevadm", "settle", "--timeout=10"])
        return target

    def _close(self, key: str, *, dead: bool = False) -> None:
        name = NAME_PREFIX + key
        for attempt in range(5):
            if self._mapping(name) is None:
                return
            result = self._command(["cryptsetup", "close", name], timeout=60)
            if result.returncode == 0 or self._mapping(name) is None:
                return
            self._sleep(1)
        if dead:
            # A process still holds the filesystem of the missing disk: the
            # kernel removes the mapping when it lets go. Not `cryptsetup close
            # --deferred`: 2.7.5 (Debian 13) crashes when the device is gone.
            self._command(["dmsetup", "remove", "--deferred", name], timeout=60)
            return
        raise DirectDiskError("lock_failed", "The disk is unmounted but its encrypted volume is still in use.")

    # --- mount --------------------------------------------------------------------

    def mount(self, serial: str, volume: Volume, *, key: str | None = None) -> dict[str, Any]:
        if volume.encrypted and not key:
            raise DirectDiskError("key_missing", "Encryption needs a key.")
        self.require_tools("systemd-mount", *(("cryptsetup",) if volume.encrypted else ()))
        return self._start("mount", serial, lambda step: self._mount(serial, volume, key, step), (key,))

    def _mount(self, serial: str, volume: Volume, key: str | None, step: Callable[[str], None]) -> dict[str, Any]:
        name = disk_key(serial)
        path = f"{MOUNT_ROOT}/{name}"
        if self._dead(name):
            step("clean")
            self._drop_dead(name, needed=True)
        disk = self._present(serial)
        if disk.usb is None:
            raise DirectDiskError("not_usb", "This disk is not connected over USB.")
        guests = self._guests(disk)
        if guests:
            raise DirectDiskError("passed_to_guest", "This disk is passed to a VM or a container.", guests=guests)
        device = self._own_partition(serial, volume)
        if not self._layers(name):
            if volume.encrypted:
                assert key is not None
                step("unlock")
                device = self._open(serial, volume, key)
            kind, uuid = self._probe(device)
            if kind != "ext4" or uuid != volume.fs_uuid.lower():
                if volume.encrypted:
                    self._close(name)
                raise DirectDiskError("filesystem_mismatch", "The filesystem on the disk is not the one PBO created.")
            self._refuse_other_mount(serial, volume, path)
            step("mount")
            self._mount_point(path)
            self._mount_by_pid1(path, device)
        step("verify")
        self._verify(serial, volume, name)
        self._dump_folder(path)
        return {"mounted": True}

    def _refuse_other_mount(self, serial: str, volume: Volume, path: str) -> None:
        numbers = {_devno(node) for node in self._present(serial).nodes}
        mapping = self._mapping(NAME_PREFIX + disk_key(serial))
        if mapping:
            numbers.add(str(mapping["devno"]))
        others = sorted({mount["path"] for mount in self._mountinfo() if mount["devno"] in numbers and mount["path"] != path})
        if others:
            raise DirectDiskError("mounted", f"This disk is already mounted elsewhere: {', '.join(others)}.", paths=others)

    def _mount_point(self, path: str) -> None:
        """An empty directory nothing can write into while the disk is away."""
        for folder in (MOUNT_ROOT, path):
            target = self._on_host(folder)
            try:
                info = os.lstat(target)
            except FileNotFoundError:
                target.mkdir(mode=0o755)
                continue
            if not stat.S_ISDIR(info.st_mode):
                raise DirectDiskError("mountpoint_unsafe", f"{folder} exists and is not a directory.", path=folder)
        if os.listdir(self._on_host(path)):
            raise DirectDiskError("mountpoint_not_empty", f"{path} holds files: move them away first.", path=path)
        # Not every filesystem knows this flag; Proxmox also checks the mount (is_mountpoint).
        self._command(["chattr", "+i", str(self._on_host(path))])

    def _mount_by_pid1(self, path: str, device: str) -> None:
        unit = self._unit(path)
        self._command(["systemctl", "reset-failed", unit])
        since = int(time.time())
        result = self._command(
            [
                "systemd-mount", "--no-ask-password", "--fsck=yes", "--type=ext4",
                f"--options={','.join(MOUNT_OPTIONS)}", "--description=Proxmox Backup Orchestrator disk", device, path,
            ],
            timeout=7200,
        )  # fmt: skip
        if result.returncode != 0:
            culprits, detail = self._why_not_mounted(path, device, since)
            detail = "\n".join(part for part in (result.stderr[:300], detail) if part)[:MAX_DETAIL]
            self._command(["systemctl", "reset-failed", unit])  # read: not left among the failed units
            if culprits:
                names = ", ".join(culprits)
                raise DirectDiskError("mount_dependency_failed", f"The disk was not mounted because of {names}, on the host.", units=culprits, detail=detail)
            raise DirectDiskError("mount_failed", f"systemd could not mount the disk: {result.stderr[:300]}", detail=detail)

    def _why_not_mounted(self, path: str, device: str, since: int) -> tuple[list[str], str]:
        """The units to blame, and what systemd knows about the failure. The mount
        depends on the folders above it (/mnt may be a filesystem of its own), on
        the device and on its fsck, and each of them on others."""
        try:
            return self._read_failure(path, device, since)
        except DirectDiskError as exc:  # never hides the failure itself
            return [], str(exc)

    def _read_failure(self, path: str, device: str, since: int) -> tuple[list[str], str]:
        unit = self._unit(path)
        parents = [self._unit(str(parent)) for parent in PurePosixPath(path).parents if str(parent) != "/"]
        devices = [_escape_unit(name) for name in dict.fromkeys((device, os.path.realpath(device)))]
        seeds = [unit, *parents, *(f"{name}.device" for name in devices), *(f"systemd-fsck@{name}.service" for name in devices)]
        units: dict[str, dict[str, str]] = {}
        wanted = seeds
        while wanted and len(units) < MAX_UNITS:
            found = self._show_units(wanted[: MAX_UNITS - len(units)])
            units.update(found)
            required = {name for item in found.values() for key in ("Requires", "Requisite", "BindsTo") for name in item.get(key, "").replace('"', "").replace("\\\\", "\\").split()}
            wanted = sorted(name for name in required if name not in units and not name.endswith((".slice", ".target", ".socket")) and name != "-.mount")

        self._command(["journalctl", "--sync"], timeout=20)
        selection = [part for name in units for part in ("--unit", name)]
        journal = self._command(["journalctl", "--quiet", "--no-pager", "--output=cat", f"--since=@{since}", "--lines=40", *selection], timeout=20).stdout

        # The states that say why; a unit nobody has ever heard of only counts when another one requires it.
        jobs = dict(_FAILED_JOB.findall(journal))
        bad = {}
        for name, item in units.items():
            broken = item.get("LoadState") in {"error", "bad-setting"} or item.get("LoadState") in {"not-found", "masked"} and name not in seeds
            if name == unit or name in jobs or broken or item.get("ActiveState") == "failed" or item.get("Result", "success") != "success":
                bad[name] = item
        lines = [
            f"{name}: ActiveState={item.get('ActiveState', '?')} Result={jobs.get(name) or item.get('Result') or '?'}"
            + (f" LoadState={item['LoadState']}" if item.get("LoadState") not in {None, "loaded"} else "")
            for name, item in bad.items()
        ]
        useful = [line.strip()[:220] for line in journal.splitlines() if line.strip() and "dmesg(1)" not in line and not line.startswith("Reloading")]
        return [name for name in bad if name != unit], "\n".join([*lines, *useful[-10:]])

    def _show_units(self, names: list[str]) -> dict[str, dict[str, str]]:
        wanted = "--property=Id,LoadState,ActiveState,Result,Requires,Requisite,BindsTo"
        text = self._command(["systemctl", "show", wanted, "--", *names], timeout=20).stdout
        blocks = [dict(line.partition("=")[::2] for line in block.splitlines()) for block in text.split("\n\n")]
        return {block["Id"]: block for block in blocks if block.get("Id")}

    @staticmethod
    def _unit(path: str) -> str:
        return path.strip("/").replace("/", "-") + ".mount"  # letters and digits only: nothing to escape

    def _expected_devno(self, serial: str, volume: Volume) -> str | None:
        if volume.encrypted:
            mapping = self._mapping(NAME_PREFIX + disk_key(serial))
            return str(mapping["devno"]) if mapping else None
        part = self._present(serial).partition(volume.partuuid)
        return _devno(part) if part else None

    def _verify(self, serial: str, volume: Volume, key: str) -> None:
        """Seen by the host (PID 1), from this very disk, with the right options."""
        layers = self._layers(key)
        expected = self._expected_devno(serial, volume)
        if not layers:
            raise DirectDiskError("mount_not_visible", "The disk is not mounted for the host (/proc/1/mountinfo).")
        if expected is None or [layer["devno"] for layer in layers] != [expected]:
            raise DirectDiskError("mountpoint_taken", f"Something else is mounted on {MOUNT_ROOT}/{key}.")
        missing = [option for option in MOUNT_OPTIONS if option not in layers[0]["options"]]
        if missing or "ro" in layers[0]["options"]:
            raise DirectDiskError("mount_options", "The disk is mounted without the expected options.", missing=missing or ["rw"])

    def _dump_folder(self, path: str) -> None:
        """`dump` is where Proxmox writes backups; it does not create it (create-subdirs is off)."""
        target = self._on_host(f"{path}/dump")
        try:
            if not stat.S_ISDIR(os.lstat(target).st_mode):
                raise DirectDiskError("mountpoint_unsafe", f"{path}/dump exists and is not a directory.", path=f"{path}/dump")
        except FileNotFoundError:
            target.mkdir(mode=0o755)

    # --- unfinished backups -------------------------------------------------------

    def clean_dump(self, serial: str, volume: Volume, *, upid: str, names: list[str]) -> dict[str, Any]:
        """Removes what one vzdump task left unfinished, or the small files of a
        backup that is no longer there (agent/dump_files.py): exact names only,
        once the task is over, on the volume PBO prepared."""
        task = dump_files.parse_task(upid)
        if task is None:
            raise DirectDiskError("task_invalid", "This is not the identifier of a vzdump task for one machine.")
        for name in names:
            if not (dump_files.is_unfinished_name(name, task) or dump_files.is_companion_name(name, task)):
                raise DirectDiskError("file_refused", "Only an unfinished file of this very task can be removed.")
        key = disk_key(serial)
        with self._lock:
            current = self._running.get(key)
            if current is not None:
                raise DirectDiskError("disk_busy", "Another operation is running on this disk.", kind=current["kind"], step=current["step"])
            self._running[key] = {"kind": "clean_dump", "status": "running", "step": "check", "started_at": _now()}
        try:
            if dump_files.is_alive(task, _read(self.paths.proc / str(task.pid) / "stat")):
                raise DirectDiskError("task_running", "The vzdump task is still running: nothing was removed.")
            return {"ok": True, "removed": self._clean_dump(serial, volume, key, names)}
        finally:
            with self._lock:
                self._running.pop(key, None)

    def _clean_dump(self, serial: str, volume: Volume, key: str, names: list[str]) -> list[str]:
        path = f"{MOUNT_ROOT}/{key}/dump"
        with self._opened_dump(serial, volume) as folder:
            return [name for name in names if self._remove_unfinished(folder, path, name)]

    @contextmanager
    def _opened_dump(self, serial: str, volume: Volume) -> Iterator[int]:
        """The folder `dump` of the volume PBO prepared, checked on the way. Not
        kept open: it would prevent the unmount."""
        key = disk_key(serial)
        part = self._present(serial).partition(volume.partuuid)
        if part is None:
            raise DirectDiskError("volume_missing", "The partition PBO prepared is not on this disk any more.")
        if volume.encrypted and _devno(part) not in (self._mapping(NAME_PREFIX + key) or {"under": []})["under"]:
            raise DirectDiskError("mount_not_visible", "The volume of this disk is not unlocked.")
        self._verify(serial, volume, key)
        path = f"{MOUNT_ROOT}/{key}/dump"
        try:
            folder = dump_files.open_folder(str(self._on_host(path)))
        except OSError:
            raise DirectDiskError("mountpoint_unsafe", f"{path} is not a plain directory.", path=path) from None
        try:
            if self._devno_of(folder) != self._layers(key)[0]["devno"]:
                raise DirectDiskError("mountpoint_unsafe", f"{path} is not on the disk.", path=path)
            yield folder
        finally:
            os.close(folder)

    def _devno_of(self, descriptor: int) -> str:
        device = os.fstat(descriptor).st_dev
        return f"{os.major(device)}:{os.minor(device)}"

    def _remove_unfinished(self, folder: int, path: str, name: str) -> bool:
        try:
            info = os.stat(name, dir_fd=folder, follow_symlinks=False)
        except FileNotFoundError:
            return False  # vzdump removed it itself
        if not dump_files.is_expected_kind(info, name):
            raise DirectDiskError("file_refused", f"{name} is not what vzdump creates under this name.")
        if name.endswith((".log", ".sha256")) and dump_files.has_backup(folder, name):
            raise DirectDiskError("file_refused", f"The backup of {name} is still on the disk.")
        files = dump_files.files_of(folder, name)
        users = self._processes_on(lambda opened: (opened.st_dev, opened.st_ino) in files)
        users += [{"pid": None, "name": mount["path"]} for mount in self._mountinfo() if mount["path"].startswith(f"{path}/{name}")]
        if users:
            raise DirectDiskError("disk_in_use", f"{name} is still open.", users=users)
        try:
            dump_files.remove(folder, name)
        except OSError as exc:
            raise DirectDiskError("file_not_removed", f"{name} could not be removed: {exc.strerror}.") from None
        logger.info("Direct disk: unfinished backup removed: %s", name)
        return True

    # --- verification -------------------------------------------------------------

    def verify(self, serial: str, volume: Volume, *, job: str, name: str, sha256: str | None = None) -> dict[str, Any]:
        """Reads one finished backup back from the disk (agent/verify_dump.py): a
        full test, or a comparison with `sha256` when it is known. Asked again
        with the same `job`, it answers where it is: the app follows it that
        way, and after a restart of the agent the reading simply starts over."""
        kind = verify_dump.ARCHIVE.fullmatch(name)
        if kind is None:
            raise DirectDiskError("file_refused", "Only a backup made by PBO can be verified.")
        with self._lock:
            current = self._check
            if current is not None and current["job"] == job:
                return dict(current)
            if current is not None and current["status"] == "running":
                raise DirectDiskError("verify_busy", "Another backup is being verified.")
            check: dict[str, Any] = {"ok": True, "job": job, "started": time.time_ns(), "status": "running", "bytes": 0, "total": 0}
            self._check = check
        try:
            self.require_verify_tools(kind["kind"] if sha256 is None else None)
            with self._opened_dump(serial, volume) as folder:
                try:
                    descriptor = verify_dump.open_backup(folder, name)
                except OSError as exc:
                    raise DirectDiskError("file_missing", f"{name} cannot be opened: {exc.strerror or 'not a plain file'}.") from None
                try:
                    before = os.fstat(descriptor)
                    check["total"] = before.st_size
                    environment = {**os.environ, "LC_ALL": "C"}
                    self._checker = subprocess.Popen(
                        verify_dump.command(kind["kind"], sha256 is None),
                        stdin=descriptor, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env=environment, start_new_session=True,
                    )  # fmt: skip
                finally:
                    os.close(descriptor)
        except BaseException:
            with self._lock:
                self._check = None
            raise
        child = self._checker
        if check["status"] == "cancelled":  # asked while the program was starting
            self._stop_check(child)
        work = threading.Thread(target=self._follow_check, args=(serial, volume, name, sha256, before, check, child), name="verify", daemon=True)
        work.start()
        if not self._background:
            work.join()
        with self._lock:
            return dict(check)

    def require_verify_tools(self, kind: str | None) -> None:
        for tool in ("zstd", kind) if kind else ():
            if self._which(tool) is None:
                package = verify_dump.PACKAGES[tool]
                raise DirectDiskError(
                    "tool_missing", f"The command `{tool}` is missing on the Proxmox host: apt-get install {package}", tool=tool, package=package
                )

    def _follow_check(
        self, serial: str, volume: Volume, name: str, sha256: str | None, before: os.stat_result, check: dict[str, Any], child: subprocess.Popen[str]
    ) -> None:
        answer: dict[str, Any] = {}
        assert child.stdout is not None
        for line in child.stdout:
            try:
                answer = json.loads(line)
            except ValueError:
                continue
            with self._lock:
                check["bytes"] = int(answer.get("bytes") or 0)
        child.wait()
        try:
            outcome = self._outcome(serial, volume, name, sha256, before, answer)
        except Exception as exc:  # noqa: BLE001 - nothing is known about the backup
            logger.warning("Verification of %s without a result (%s)", name, type(exc).__name__)
            outcome = {"result": "unverified", "code": "test_interrupted", "sha256": None}
        with self._lock:
            if check["status"] == "running":
                check.update(outcome, status="done")
            if self._checker is child:
                self._checker = None
        logger.info("Verification of %s: %s (%s)", name, check.get("result", check["status"]), check.get("code"))

    def _outcome(
        self, serial: str, volume: Volume, name: str, sha256: str | None, before: os.stat_result, answer: dict[str, Any]
    ) -> dict[str, Any]:
        result, code, found = answer.get("result"), answer.get("code"), answer.get("sha256")
        if result is None:  # killed: the agent or the host stops, or the operator cancelled
            return {"result": "unverified", "code": "test_interrupted", "sha256": None}
        if result == "ok" and sha256 is not None and found != sha256:
            result, code = "damaged", "checksum_mismatch"
        try:
            with self._opened_dump(serial, volume) as folder:
                if not verify_dump.same_file(folder, name, before):
                    result, code = "unverified", "file_changed"
                if result != "unverified":
                    try:
                        verify_dump.write_note(folder, name, sha256 or (found if result == "ok" else None), str(result))
                    except OSError as exc:  # full or failing disk: PBO keeps the result anyway
                        logger.warning("The checksum of %s was not written on the disk (%s)", name, exc.strerror)
        except DirectDiskError:  # pulled out: what was read says nothing about the backup
            return {"result": "unverified", "code": "disk_gone", "sha256": None}
        return {"result": result, "code": code, "sha256": found if result == "ok" else None}

    def cancel_verify(self, job: str) -> dict[str, Any]:
        with self._lock:
            check, child = self._check, self._checker
            if check is None or check["job"] != job or check["status"] != "running":
                return {"ok": True, "cancelled": False}
            check["status"] = "cancelled"
        if child is not None:
            self._stop_check(child)
        return {"ok": True, "cancelled": True}

    @staticmethod
    def _stop_check(child: subprocess.Popen[str]) -> None:
        for number in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(child.pid, number)
                child.wait(timeout=10)
                return
            except ProcessLookupError:
                return
            except subprocess.TimeoutExpired:
                continue

    # --- unmount ------------------------------------------------------------------

    def unmount(self, serial: str, *, spin_down: bool = False) -> dict[str, Any]:
        """Also the way out for a disk that was pulled out."""
        return self._start("unmount", serial, lambda step: self._unmount(serial, spin_down, step))

    def _unmount(self, serial: str, spin_down: bool, step: Callable[[str], None]) -> dict[str, Any]:
        name = disk_key(serial)
        path = f"{MOUNT_ROOT}/{name}"
        if self._dead(name):
            step("clean")
            self._drop_dead(name)
            return {"pulled": True}
        if self._layers(name):
            step("sync")
            self._must("sync_failed", ["sync", "-f", str(self._on_host(path))], timeout=1800)
            step("unmount")
            self._refuse_busy(name)
            result = self._command(["systemctl", "stop", self._unit(path)], timeout=300)
            if self._layers(name):
                self._refuse_busy(name)
                raise DirectDiskError("unmount_failed", f"The disk is still mounted: {(result.stderr or 'unknown reason')[:300]}")
        if self._mapping(NAME_PREFIX + name) is not None:
            step("lock")
            self._close(name)
        disk = self.find(serial)
        if spin_down and disk is not None:
            step("spin_down")
            self._spin_down(disk.path)
        return {"pulled": False}

    def _refuse_busy(self, key: str) -> None:
        users = self.busy(key)
        if users:
            names = ", ".join(f"{user['name']} ({user['pid']})" if user.get("pid") else user["name"] for user in users)
            raise DirectDiskError("disk_in_use", f"The disk is in use by {names}.", users=users)

    def busy(self, key: str) -> list[dict[str, Any]]:
        """Who keeps the disk mounted: processes, loop devices, mounts below it."""
        path = f"{MOUNT_ROOT}/{key}"
        numbers = {layer["devno"] for layer in self._layers(key)}
        users = self._processes_on(lambda info: f"{os.major(info.st_dev)}:{os.minor(info.st_dev)}" in numbers)
        try:
            loops = sorted((self.paths.sys / "block").glob("loop*/loop/backing_file"))
        except OSError:
            loops = []
        users += [{"pid": None, "name": item.parts[-3]} for item in loops if (_read(item) or "").startswith(f"{path}/")]
        users += [{"pid": None, "name": mount["path"]} for mount in self._mountinfo() if mount["path"].startswith(f"{path}/")]
        return users

    def _drop_dead(self, key: str, *, needed: bool = False) -> None:
        """The disk is gone: detach what is left. Never used on a disk that is
        there. `needed`: the disk came back and its names must be free again."""
        path = f"{MOUNT_ROOT}/{key}"
        for _ in range(16):
            layers = self._layers(key)
            if not layers or not self._dead(key):
                break
            # In a transient service of PID 1: the namespace of the host, not ours.
            self._must("lazy_unmount_failed", ["systemd-run", "--quiet", "--wait", "--collect", "umount", "--lazy", path], timeout=120)
        self._command(["systemctl", "reset-failed", self._unit(path)])  # not left among the failed units
        mapping = self._mapping(NAME_PREFIX + key)
        if mapping is not None and all(self._gone(number) for number in mapping["under"]):
            self._close(key, dead=True)
        if needed and self._dead(key):
            raise DirectDiskError("stale_volume_in_use", "A program still has files open from before the disk was pulled out: stop it, then try again.")


def _fstab_sources(text: str) -> list[str]:
    """First field of each line of an fstab."""
    lines = (line.split() for line in text.splitlines())
    return [_unescape(fields[0]) for fields in lines if fields and not fields[0].startswith("#")]


def _unit_sources(text: str) -> list[str]:
    """`What=` of a .mount unit."""
    pairs = (line.partition("=") for line in text.splitlines())
    return [value.strip() for name, _, value in pairs if name.strip() == "What" and value.strip()]


def _names_disk(source: str, disk: Disk) -> bool:
    """Is this mount source (TAG=value or /dev/...) one of the devices of the disk?
    Whole values only: a label may be part of another one."""
    tag, equals, value = source.partition("=")
    if equals and tag.upper() in TAG_COLUMNS:
        return _has_tag(disk, tag.upper(), value.strip("\"'"))
    if not source.startswith("/dev/"):
        return False
    link = _BY_TAG.match(source)
    if link:  # also true when udev has not made this link
        value = re.sub(r"\\x([0-9a-fA-F]{2})", lambda code: chr(int(code[1], 16)), link[2])
        if _has_tag(disk, link[1].upper(), value):
            return True
    devices = {str(node.get("path")) for node in disk.nodes}
    return source in devices or os.path.realpath(source) in devices | {os.path.realpath(path) for path in devices}


def _has_tag(disk: Disk, tag: str, value: str) -> bool:
    values = {str(node[TAG_COLUMNS[tag]]) for node in disk.nodes if node.get(TAG_COLUMNS[tag])}
    if tag.endswith("UUID"):  # written in either case
        return value.lower() in {item.lower() for item in values}
    return value in values


def _escape_unit(path: str) -> str:
    """systemd-escape --path"""
    return "".join(
        "-" if char == "/" else char if char.isascii() and (char.isalnum() or char in ":_.") else "".join(f"\\x{byte:02x}" for byte in char.encode())
        for char in path.strip("/")
    )


def _flatten(node: dict[str, Any]) -> Iterator[dict[str, Any]]:
    yield node
    for child in node.get("children") or []:
        yield from _flatten(child)


def _truthy(value: Any) -> bool:
    return value is True or str(value).strip() == "1"


def _link(path: Path) -> str | None:
    try:
        return os.readlink(path)
    except OSError:
        return None


def _usb_id(value: str) -> str:
    """`0x1058:25a3` and `1058:25a3` are the same device."""
    return value.lower().replace("0x", "")


# The one instance behind the routes: it holds the "one operation per disk" lock.
disks = DirectDisks()
