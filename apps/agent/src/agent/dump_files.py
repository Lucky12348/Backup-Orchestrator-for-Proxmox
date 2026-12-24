"""Files a vzdump task left unfinished on a backup disk (mode "direct").

vzdump writes `<stem>.vma.dat` (VM) or `<stem>.tar.dat` (container) and renames
it once the copy is complete; `<stem>.tmp` is its working directory. It removes
them itself, except when it was killed or lost its disk.

This module only knows names, times and one opened directory. A file goes when
the caller names it exactly, when the name is one of those temporary ones, for
the machine of the task, and not older than the task. A finished backup
(`.vma.zst`, `.tar.zst`…), its `.notes` or `.protected` never match.

Two small files go the same way, once there is no backup next to them any more:
the `.log` of a copy that failed, and the `.sha256` PBO wrote (verify_dump.py).
"""

from __future__ import annotations

import os
import re
import shutil
import stat
from dataclasses import dataclass
from datetime import datetime

_UNFINISHED = re.compile(
    r"vzdump-(?:(?P<vm>qemu)|(?P<ct>lxc))-(?P<vmid>[1-9][0-9]{2,8})-(?P<at>[0-9]{4}_[0-9]{2}_[0-9]{2}-[0-9]{2}_[0-9]{2}_[0-9]{2})"
    r"\.(?:tmp|(?(vm)vma|tar)\.dat)",
    re.ASCII,
)
_COMPANION = re.compile(
    r"(?P<stem>vzdump-(?:(?P<vm>qemu)|lxc)-(?P<vmid>[1-9][0-9]{2,8})-(?P<at>[0-9]{4}_[0-9]{2}_[0-9]{2}-[0-9]{2}_[0-9]{2}_[0-9]{2}))"
    r"\.(?:log|(?(vm)vma|tar)\.zst\.sha256)",
    re.ASCII,
)
_BACKUP_SUFFIX = re.compile(r"\.(?:vma|tar)(?:\.(?:zst|gz|lzo|bz2))?")
_UPID = re.compile(
    r"UPID:[A-Za-z0-9][A-Za-z0-9.-]{0,62}:(?P<pid>[0-9A-Fa-f]{8,}):(?P<pstart>[0-9A-Fa-f]{8,}):(?P<start>[0-9A-Fa-f]{8}):vzdump:(?P<vmid>[1-9][0-9]{2,8}):[^:\s/]+:",
    re.ASCII,
)
CLOCK_TOLERANCE = 2  # seconds


@dataclass(frozen=True)
class Task:
    """A vzdump task of Proxmox, read from its UPID."""

    pid: int
    pstart: int  # start time of the process, in clock ticks (/proc/<pid>/stat, field 22)
    started_at: int
    vmid: str


def parse_task(upid: str) -> Task | None:
    match = _UPID.fullmatch(upid)
    if match is None:
        return None
    return Task(int(match["pid"], 16), int(match["pstart"], 16), int(match["start"], 16), match["vmid"])


def is_alive(task: Task, stat_line: str | None) -> bool:
    """The process of the task still runs. `stat_line` = /proc/<pid>/stat; the
    start time tells it from another process that got the same number."""
    if not stat_line:
        return False
    fields = stat_line.rpartition(")")[2].split()  # the name, in parentheses, may hold anything
    if len(fields) < 20 or fields[0] == "Z":
        return False
    return fields[19] == str(task.pstart)


def is_unfinished_name(name: str, task: Task) -> bool:
    """A temporary name of vzdump, for the machine of this task, not older than it."""
    return _belongs(_UNFINISHED.fullmatch(name), task)


def is_companion_name(name: str, task: Task) -> bool:
    """The .log of vzdump or the .sha256 of PBO, for a copy made by this task."""
    return _belongs(_COMPANION.fullmatch(name), task)


def has_backup(folder: int, name: str) -> bool:
    """The backup this companion file is about is still there."""
    match = _COMPANION.fullmatch(name)
    assert match is not None
    stem = match["stem"]
    return any(entry.startswith(stem) and _BACKUP_SUFFIX.fullmatch(entry[len(stem) :]) for entry in os.listdir(folder))


def _belongs(match: re.Match[str] | None, task: Task) -> bool:
    if match is None or match["vmid"] != task.vmid:
        return False
    try:
        local = datetime.strptime(match["at"], "%Y_%m_%d-%H_%M_%S")
        # Host local time: an hour that exists twice (end of DST) is read both ways.
        written = max(local.replace(fold=fold).timestamp() for fold in (0, 1))
    except (ValueError, OverflowError, OSError):
        return False
    return written >= task.started_at - CLOCK_TOLERANCE


def open_folder(path: str) -> int:
    """The directory itself: a symbolic link in its place is refused."""
    return os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)


def is_expected_kind(info: os.stat_result, name: str) -> bool:
    """A plain file, or a real directory for `.tmp`; never a link."""
    return stat.S_ISDIR(info.st_mode) if name.endswith(".tmp") else stat.S_ISREG(info.st_mode)


def files_of(folder: int, name: str) -> set[tuple[int, int]]:
    """(device, inode) of the file, or of everything in the directory."""
    info = os.stat(name, dir_fd=folder, follow_symlinks=False)
    found = {(info.st_dev, info.st_ino)}
    if stat.S_ISDIR(info.st_mode):
        for _root, folders, files, descriptor in os.fwalk(name, dir_fd=folder, follow_symlinks=False):
            for entry in (*folders, *files):
                child = os.stat(entry, dir_fd=descriptor, follow_symlinks=False)
                found.add((child.st_dev, child.st_ino))
    return found


def remove(folder: int, name: str) -> None:
    if name.endswith(".tmp"):
        shutil.rmtree(name, dir_fd=folder)  # never follows a link (rmtree.avoids_symlink_attacks)
    else:
        os.unlink(name, dir_fd=folder)
    os.fsync(folder)
