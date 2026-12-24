"""Reading a finished vzdump backup back from its disk (mode "direct").

`python -m agent.verify_dump <vma|tar> <test|hash>` reads the file given as its
standard input, once, and computes its SHA-256. With `test`, the same bytes go
through what a restore uses: `zstd -d`, then `vma verify` (VM) or a full read of
the archive by `tar` (container). It prints one JSON line per second, then one
with the result. A process of its own, at a low priority: the agent stays
responsive, and killing it cancels everything.

Read in the sources of pve-qemu (vma.c, vma-reader.c): `vma verify -` reads its
standard input and writes nothing; `vma` checks the headers, the order and the
presence of every block, not the data itself, whose integrity comes from the
checksum of zstd. On an error it aborts: core dumps are turned off here.

Results: "ok", "damaged" (the archive is wrong), "read_error" (the disk does not
give the data back), "unverified" (nothing can be said: file changed, program
missing or killed). In doubt, never "damaged".
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from typing import Any

from agent import dump_files

BLOCK = 1024**2
DROP_EVERY = 64 * 1024**2
TOOL_PATIENCE = 600.0
CONSUMERS = {"vma": ["vma", "verify", "-"], "tar": ["tar", "--list", "--file=-"]}
PACKAGES = {"zstd": "zstd", "vma": "pve-qemu-kvm", "tar": "tar"}
ARCHIVE = re.compile(r"vzdump-(?:(?P<vm>qemu)|lxc)-[1-9][0-9]{2,8}-[0-9]{4}(?:_[0-9]{2}){2}-[0-9]{2}(?:_[0-9]{2}){2}\.(?P<kind>(?(vm)vma|tar))\.zst", re.ASCII)

# What vma says when it read the archive and found it wrong (vma-reader.c).
_VMA_DAMAGE = re.compile(r"verify failed - |vma header|not a vma file|wrong vma|vma contains invalid")
# What zstd and tar say about the machine they run on, not about the archive.
_NOT_THE_ARCHIVE = re.compile(r"memory|allocat|broken pipe|write error|cannot write|permission|shared librar", re.IGNORECASE)
_PIPE_CLOSED = {-13}


# --- in the child process ------------------------------------------------------------


class Pipeline:
    """zstd | vma or tar, fed block by block."""

    def __init__(self, kind: str) -> None:
        self.kind = kind
        self.said = [tempfile.TemporaryFile() for _ in range(2)]
        self.zstd = subprocess.Popen(["zstd", "-q", "-d", "-c", "--"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.said[0])
        self.consumer = subprocess.Popen(CONSUMERS[kind], stdin=self.zstd.stdout, stdout=subprocess.DEVNULL, stderr=self.said[1])
        assert self.zstd.stdout is not None
        self.zstd.stdout.close()

    def feed(self, block: bytes) -> bool:
        """False: a program stopped before the end, it already knows enough."""
        assert self.zstd.stdin is not None
        try:
            self.zstd.stdin.write(block)
            self.zstd.stdin.flush()
            return True
        except BrokenPipeError:
            return False

    def verdict(self) -> tuple[str, str | None]:
        assert self.zstd.stdin is not None
        try:
            self.zstd.stdin.close()
        except BrokenPipeError:
            pass
        try:
            codes = [process.wait(timeout=TOOL_PATIENCE) for process in (self.zstd, self.consumer)]
        except subprocess.TimeoutExpired:
            return "unverified", "tool_failed"
        texts = []
        for file in self.said:
            file.seek(0)
            texts.append(file.read(4000).decode("utf-8", "replace"))
        return judge(self.kind, codes, texts)


def judge(kind: str, codes: list[int], texts: list[str]) -> tuple[str, str | None]:
    """(result, code) from the exit statuses and messages of zstd and of vma or tar."""
    (zstd, consumer), (zstd_said, consumer_said) = codes, texts
    if not any(codes):
        return "ok", None
    if any(code in {-1, -2, -9, -15} for code in codes):  # someone, or a lack of memory
        return "unverified", "test_interrupted"
    # zstd first: what it could not decompress, nobody can judge after it.
    if zstd and zstd not in _PIPE_CLOSED and not _NOT_THE_ARCHIVE.search(zstd_said):
        return "damaged", "archive_unreadable"
    if consumer and kind == "vma" and _VMA_DAMAGE.search(consumer_said):
        return "damaged", "archive_invalid"
    if consumer == 2 and kind == "tar" and not _NOT_THE_ARCHIVE.search(consumer_said):
        return "damaged", "archive_invalid"
    return "unverified", "tool_failed"


def _identity(info: os.stat_result) -> list[int]:
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns]


def read_back(descriptor: int, kind: str, test: bool, tell: Any) -> dict[str, Any]:
    before = os.fstat(descriptor)
    # What is still in memory is written, then forgotten, for this file only: the
    # data read below comes from the disk.
    os.fsync(descriptor)
    os.posix_fadvise(descriptor, 0, 0, os.POSIX_FADV_DONTNEED)
    pipeline = Pipeline(kind) if test else None
    digest = hashlib.sha256()
    done = dropped = 0
    whole = True
    while True:
        try:
            block = os.pread(descriptor, BLOCK, done)
        except OSError:
            return {"result": "read_error", "code": "disk_read_error", "bytes": done}
        if not block:
            break
        digest.update(block)
        done += len(block)
        if pipeline is not None and not pipeline.feed(block):
            whole = False
            break
        if done - dropped >= DROP_EVERY:  # the memory of the host is for its machines
            os.posix_fadvise(descriptor, dropped, done - dropped, os.POSIX_FADV_DONTNEED)
            dropped = done
        tell(done)
    result, code = pipeline.verdict() if pipeline is not None else ("ok", None)
    if _identity(os.fstat(descriptor)) != _identity(before) or (whole and done != before.st_size):
        return {"result": "unverified", "code": "file_changed", "bytes": done}
    if result == "ok" and not whole:
        result, code = "unverified", "tool_failed"
    return {"result": result, "code": code, "bytes": done, "sha256": digest.hexdigest() if whole else None}


def _low_priority() -> None:
    import resource

    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    os.nice(19)
    try:
        subprocess.run(["ionice", "-c", "2", "-n", "7", "-p", str(os.getpid())], capture_output=True, check=False, timeout=10)
    except (OSError, subprocess.SubprocessError):
        pass


def main(argv: list[str]) -> int:
    kind, mode = argv
    told = [time.monotonic()]

    def tell(done: int) -> None:
        if time.monotonic() - told[0] >= 1:
            told[0] = time.monotonic()
            print(json.dumps({"bytes": done}), flush=True)

    _low_priority()
    print(json.dumps(read_back(0, kind, mode == "test", tell)), flush=True)
    return 0


# --- in the agent -------------------------------------------------------------------


def command(kind: str, test: bool) -> list[str]:
    return [sys.executable, "-m", "agent.verify_dump", kind, "test" if test else "hash"]


def open_backup(folder: int, name: str) -> int:
    """The file itself, for reading: never a link, nor something else than a file."""
    descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
    if not dump_files.is_expected_kind(os.fstat(descriptor), name):
        os.close(descriptor)
        raise FileNotFoundError(name)
    return descriptor


def same_file(folder: int, name: str, before: os.stat_result) -> bool:
    try:
        return _identity(os.stat(name, dir_fd=folder, follow_symlinks=False)) == _identity(before)
    except OSError:
        return False


def write_note(folder: int, name: str, sha256: str | None, result: str) -> None:
    """`<backup>.sha256`, next to it: `sha256sum -c` reads it without PBO (lines
    starting with # are comments). Complete or absent, never half written."""
    lines = [
        "# Proxmox Backup Orchestrator, to check without it: sha256sum -c *.sha256",
        f"# checked: {datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}",
        f"# result: {result}",
        *([f"{sha256}  {name}"] if sha256 else []),
    ]
    temporary = f".{name}.sha256.tmp"
    try:
        os.unlink(temporary, dir_fd=folder)  # left by a power cut
    except FileNotFoundError:
        pass
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=folder)
    try:
        os.write(descriptor, ("\n".join(lines) + "\n").encode())
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    os.replace(temporary, f"{name}.sha256", src_dir_fd=folder, dst_dir_fd=folder)
    os.fsync(folder)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
