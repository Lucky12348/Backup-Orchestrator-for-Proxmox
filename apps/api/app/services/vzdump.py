"""vzdump as Proxmox runs it: its tasks, its log, the names of its files.

Read in the sources of pve-manager (PVE/VZDump.pm, PVE/API2/VZDump.pm),
qemu-server and pve-container, PVE 8 and 9; details in docs/DIRECT_MODE.md.
Nothing here knows about runs nor disks.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

LOG_CHUNK = 500
MAX_LINE = 300

UPID = re.compile(
    r"UPID:(?P<node>[A-Za-z0-9][A-Za-z0-9.-]{0,62}):(?P<pid>[0-9A-Fa-f]{8,}):[0-9A-Fa-f]{8,}:(?P<start>[0-9A-Fa-f]{8}):(?P<type>[^:\s]+):(?P<id>[^:\s]*):(?P<user>[^:\s]+):"
)
_FILE = re.compile(
    r"vzdump-(?P<kind>qemu|lxc)-(?P<vmid>[1-9]\d{2,8})-(?P<at>\d{4}_\d\d_\d\d-\d\d_\d\d_\d\d)\.(?P<ext>vma|tar)(?:\.(?:zst|gz|lzo|bz2))?"
)
_ARCHIVE = re.compile(r"^creating vzdump archive '(?P<path>[^']+)'$")
_STARTED = re.compile(r"^Backup started at (?P<at>\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)$")
_PERCENT = re.compile(r"^\s*(?P<percent>\d{1,3})% \(.+? of .+?\) in .+?, read: (?P<speed>[\d.]+ [KMGT]?i?B/s)")
_JOB = re.compile(r"^starting new backup job: vzdump (?P<options>.+)$")
# The lines worth reading in the journal of a run. Not the name nor the notes of
# a machine, nor what a hook script of the host prints: they stay in Proxmox.
_USEFUL = re.compile(
    r"^(?:Starting Backup of VM |Finished Backup of VM |Backup job finished|status = |backup mode: |mode failure - |trying 'suspend' mode"
    r"|creating vzdump archive |transferred |archive file size: |Total bytes written: |starting kvm |stopping kvm |VM quiescing"
    r"|issuing guest-agent |suspend vm|resume vm|guest is online again|create storage snapshot|temporary directory is on NFS)"
)
_FAILED = re.compile(r"^Backup of VM \d+ failed - (?P<reason>.+)$")

# Why a copy failed: first match wins, on the errors of the task.
_CAUSES: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (code, re.compile(pattern, re.IGNORECASE))
    for code, pattern in (
        ("lock_timeout", r"can't acquire lock '/var/run/vzdump\.lock'|vzdump\.lock' - got timeout"),
        ("guest_locked", r"is locked \(|can't lock file|got timeout.*lock|CT is locked|VM is locked"),
        ("guest_missing", r"unable to find VM|does not exist|no such (?:VM|container)"),
        ("permission", r"permission check failed|permission denied"),
        ("storage_offline", r"storage '[^']+' is not (?:online|enabled|available)|unable to activate storage|is not mounted"),
        ("disk_error", r"input/output error|read-only file system|transport endpoint"),
        ("stopped", r"interrupted by signal"),
    )
)


_DISK_FULL = re.compile(r"no space left on device|ENOSPC", re.IGNORECASE)


def parse_upid(value: Any) -> re.Match[str] | None:
    return UPID.fullmatch(value) if isinstance(value, str) else None


def started_at(upid: str) -> int:
    """When the task started (epoch), 0 for something that is not a UPID."""
    match = parse_upid(upid)
    return int(match["start"], 16) if match else 0


def cause(text: str) -> str:
    return next((code for code, pattern in _CAUSES if pattern.search(text)), "copy_failed")


def split_level(line: str) -> tuple[str, str]:
    """("INFO"|"WARN"|"ERROR", text) of a line of a vzdump log."""
    level, separator, text = line.partition(": ")
    if separator and level in {"INFO", "WARN", "ERROR"}:
        return level, text.rstrip()
    return ("ERROR", line.rstrip()) if line.startswith("TASK ERROR") else ("INFO", line.rstrip())


def journal_line(line: str) -> str | None:
    """What the journal of the run keeps of this line, else None."""
    level, text = split_level(line)
    if level == "INFO" and not (_USEFUL.search(text) or _DISK_FULL.search(text)):
        return None
    text = " ".join(text.split())
    return f"{level}: {text[:MAX_LINE]}" if text else None


def unfinished_names(kind: str, vmid: str, stems: list[str]) -> list[str]:
    """What the task may leave: the partial archive, its working directory."""
    ext = "vma" if kind == "qemu" else "tar"
    return [name for stem in stems for name in (f"{stem}.{ext}.dat", f"{stem}.tmp")]


@dataclass
class TaskLog:
    """What the log of one task (one machine) says, line after line."""

    vmid: str
    is_vm: bool
    file_name: str | None = None
    unfinished: list[str] = field(default_factory=list)
    percent: float | None = None
    speed: str | None = None
    waiting: bool = False  # for the global lock: another backup runs on this host
    storage: str | None = None
    errors: list[str] = field(default_factory=list)
    # zstd says it on an INFO line; the error that follows is only "broken pipe".
    disk_full: bool = False

    @property
    def _kind(self) -> str:
        return "qemu" if self.is_vm else "lxc"

    def feed(self, line: str) -> None:
        level, text = split_level(line)
        if _DISK_FULL.search(text):
            self.disk_full = True
        if level == "ERROR":
            failed = _FAILED.match(text)
            reason = failed["reason"] if failed else text
            if reason not in self.errors:
                self.errors.append(reason[:MAX_LINE])
        elif text.startswith("trying to get global lock"):
            self.waiting = True
        elif text.startswith("got global lock"):
            self.waiting = False
        elif job := _JOB.match(text):
            self.waiting = False
            words = job["options"].split()
            self.storage = next((after for word, after in zip(words, words[1:]) if word in {"--storage", "-storage"}), None)
        elif match := _STARTED.match(text):
            # The name holds the time read an instant before this line; the
            # exact one comes with "creating vzdump archive".
            at = datetime.strptime(match["at"], "%Y-%m-%d %H:%M:%S")
            stems = [f"vzdump-{self._kind}-{self.vmid}-{at - timedelta(seconds=back):%Y_%m_%d-%H_%M_%S}" for back in (0, 1, 2)]
            self.unfinished = unfinished_names(self._kind, self.vmid, stems)
        elif match := _ARCHIVE.match(text):
            name = match["path"].rsplit("/", 1)[-1]
            parts = _FILE.fullmatch(name)
            if parts and parts["vmid"] == self.vmid and parts["kind"] == self._kind:
                self.file_name = name
                self.unfinished = unfinished_names(self._kind, self.vmid, [name.split(".", 1)[0]])
        elif self.is_vm and (match := _PERCENT.match(text)):
            self.percent = min(100.0, float(match["percent"]))
            self.speed = match["speed"]


def file_time(name: str) -> datetime | None:
    """The time in a file name: local time of the host, no zone."""
    match = _FILE.fullmatch(name)
    if not match:
        return None
    try:
        return datetime.strptime(match["at"], "%Y_%m_%d-%H_%M_%S")
    except ValueError:
        return None


def guest_of(name: str) -> str | None:
    """"vm/100" or "ct/101" from the name of a backup."""
    match = _FILE.fullmatch(name)
    return f"{'vm' if match['kind'] == 'qemu' else 'ct'}/{match['vmid']}" if match else None


def is_success(exitstatus: str | None) -> bool:
    """With warnings, the backup is written and kept by Proxmox."""
    return exitstatus == "OK" or bool(exitstatus and exitstatus.startswith("WARNINGS"))
