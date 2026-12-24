"""Reading a backup back: what is good, what is damaged, and what nobody can tell.

zstd and tar are the real ones; `vma` is a stand-in (vma_standin.py) unless
Proxmox's own is installed."""

from __future__ import annotations

import errno
import hashlib
import io
import os
import shutil
import subprocess
import sys
import tarfile
import time
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent))

from agent import direct_disk, server, verify_dump  # noqa: E402
from agent.direct_disk import DirectDiskError, Volume, disk_key  # noqa: E402
from agent.dump_files import is_companion_name, parse_task  # noqa: E402
from direct_fake import ENCRYPTED, FS_UUID, KEY, LUKS_UUID, PARTUUID, RECOVERY, SERIAL, FakeDisks, Host  # noqa: E402
import vma_standin  # noqa: E402

START = int(datetime(2026, 12, 24, 10, 0, 0).timestamp())
UPID = f"UPID:pve1:0000ABCD:00012345:{START:08X}:vzdump:100:pbo@pve!pbo:"
VM = "vzdump-qemu-100-2026_12_24-10_00_03"
CT = "vzdump-lxc-101-2026_12_24-10_05_00"
NOISE = os.urandom(3 * 1024**2)

real = pytest.mark.skipif(os.name != "posix" or shutil.which("zstd") is None, reason="needs zstd and a POSIX system")


# --- names and verdicts ------------------------------------------------------------------


@pytest.mark.parametrize("name", [f"{VM}.vma.zst", f"{CT}.tar.zst"])
def test_only_finished_backups_can_be_read(name):
    assert verify_dump.ARCHIVE.fullmatch(name)
    for wrong in (name[:-4], f"../{name}", f"{name}.notes", f"{name}\n", name.replace("qemu", "lxc").replace("lxc-101", "qemu-101"), ""):
        assert not verify_dump.ARCHIVE.fullmatch(wrong), wrong


def test_small_files_of_a_copy():
    task = parse_task(UPID)
    assert is_companion_name(f"{VM}.log", task) and is_companion_name(f"{VM}.vma.zst.sha256", task)
    for wrong in (f"{VM}.vma.zst", f"{VM}.vma.zst.notes", f"{VM}.tar.zst.sha256", f"{CT}.log", VM.replace("24-10", "23-10") + ".log"):
        assert not is_companion_name(wrong, task), wrong


@pytest.mark.parametrize(
    ("kind", "codes", "texts", "expected"),
    [
        ("vma", [0, 0], ["", ""], ("ok", None)),
        ("vma", [1, 1], ["zstd: /*stdin*\\: Decoding error (36) : Restored data doesn't match checksum", ""], ("damaged", "archive_unreadable")),
        ("vma", [1, -5], ["zstd: /*stdin*\\: Read error (39) : premature end", "verify failed - x"], ("damaged", "archive_unreadable")),
        ("vma", [0, -5], ["", "** ERROR: verify failed - missing 3 clusters"], ("damaged", "archive_invalid")),
        ("vma", [-13, -5], ["", "** ERROR: can't read vma header"], ("damaged", "archive_invalid")),
        ("tar", [0, 2], ["", "tar: Unexpected EOF in archive"], ("damaged", "archive_invalid")),
        # Nothing here speaks of the archive.
        ("vma", [0, 1], ["", "usage: vma command [command options]"], ("unverified", "tool_failed")),
        ("vma", [0, 127], ["", "vma: error while loading shared libraries: libx.so"], ("unverified", "tool_failed")),
        ("vma", [1, 0], ["zstd: error : cannot allocate memory", ""], ("unverified", "tool_failed")),
        ("vma", [-9, 0], ["", ""], ("unverified", "test_interrupted")),
        ("tar", [0, -15], ["", ""], ("unverified", "test_interrupted")),
        ("tar", [1, 0], ["zstd: error 70 : Write error : Broken pipe", ""], ("unverified", "tool_failed")),
        ("tar", [0, 2], ["", "tar: memory exhausted"], ("unverified", "tool_failed")),
    ],
)
def test_a_doubt_is_never_called_damage(kind, codes, texts, expected):
    assert verify_dump.judge(kind, codes, texts) == expected


# --- real archives ---------------------------------------------------------------------


@pytest.fixture
def tools(tmp_path, monkeypatch):
    folder = tmp_path / "bin"
    folder.mkdir()
    if shutil.which("vma") is None:
        vma_standin.install(folder)
    monkeypatch.setenv("PATH", f"{folder}:{os.environ['PATH']}")
    monkeypatch.setenv("PYTHONPATH", str(Path(verify_dump.__file__).parents[1]))
    return folder


def compressed(content: bytes) -> bytes:
    return subprocess.run(["zstd", "-q", "-c"], input=content, capture_output=True, check=True).stdout


def vm_backup(tmp_path: Path) -> bytes:
    if (tmp_path / "bin/vma").exists():
        return compressed(vma_standin.archive(NOISE))
    raw, config, made = tmp_path / "disk.raw", tmp_path / "qemu-server.conf", tmp_path / "made.vma"
    raw.write_bytes(NOISE + bytes(1024**2))
    config.write_text("name: test\n", encoding="utf-8")
    subprocess.run(["vma", "create", str(made), "-c", str(config), f"drive-scsi0={raw}"], check=True, capture_output=True)
    return compressed(made.read_bytes())


def ct_backup() -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        entry = tarfile.TarInfo("./file")
        entry.size = len(NOISE)
        tar.addfile(entry, io.BytesIO(NOISE))
    return compressed(buffer.getvalue())


@pytest.fixture
def host(tmp_path):
    return Host(tmp_path)


@pytest.fixture
def disks(host, tools):
    disks = FakeDisks(host)
    disks.prepare(SERIAL, ENCRYPTED, key=KEY, recovery_key=RECOVERY)
    assert disks.mount(SERIAL, ENCRYPTED, key=KEY)["operation"]["status"] == "done"
    return disks


@pytest.fixture
def dump(host, disks):
    return host.root / "proc/1/root/mnt/pbo" / disk_key(SERIAL) / "dump"


def check(disks, name, job="run-1-1", sha256=None):
    return disks.verify(SERIAL, ENCRYPTED, job=job, name=name, sha256=sha256)


def refused(action) -> str:
    with pytest.raises(DirectDiskError) as caught:
        action()
    return caught.value.error_code


def backup_of(name: str, tmp_path: Path) -> bytes:
    return vm_backup(tmp_path) if name.endswith("vma.zst") else ct_backup()


both = pytest.mark.parametrize("name", [f"{VM}.vma.zst", f"{CT}.tar.zst"], ids=["vm", "container"])


@real
@both
def test_a_good_backup_gets_its_checksum(disks, dump, tmp_path, name):
    data = backup_of(name, tmp_path)
    (dump / name).write_bytes(data)
    expected = hashlib.sha256(data).hexdigest()
    result = check(disks, name)
    assert (result["status"], result["result"], result["sha256"], result["bytes"], result["total"]) == ("done", "ok", expected, len(data), len(data))
    note = (dump / f"{name}.sha256").read_text(encoding="utf-8")
    assert f"{expected}  {name}\n" in note and "# result: ok" in note
    # Without PBO, from the folder of the disk.
    assert subprocess.run(["sha256sum", "-c", "--strict", f"{name}.sha256"], cwd=dump, capture_output=True, check=False).returncode == 0
    assert sorted(entry.name for entry in dump.iterdir()) == [name, f"{name}.sha256"]
    # The next ones compare.
    assert check(disks, name, job="again", sha256=expected)["result"] == "ok"
    # The same job again is an answer, not another reading.
    (dump / name).write_bytes(b"x")
    assert check(disks, name, job="again", sha256=expected)["result"] == "ok"


@real
@both
def test_a_truncated_backup_is_damaged(disks, dump, tmp_path, name):
    data = backup_of(name, tmp_path)
    (dump / name).write_bytes(data[: len(data) // 2])
    result = check(disks, name)
    assert (result["result"], result["code"], result["sha256"]) == ("damaged", "archive_unreadable", None)
    assert "# result: damaged" in (dump / f"{name}.sha256").read_text(encoding="utf-8")


@real
@both
def test_one_changed_byte_is_seen_with_and_without_a_checksum(disks, dump, tmp_path, name):
    data = bytearray(backup_of(name, tmp_path))
    expected = hashlib.sha256(data).hexdigest()
    data[len(data) // 2] ^= 1
    (dump / name).write_bytes(data)
    first = check(disks, name)
    assert (first["result"], first["code"]) == ("damaged", "archive_unreadable")
    later = check(disks, name, job="later", sha256=expected)
    assert (later["result"], later["code"], later["sha256"]) == ("damaged", "checksum_mismatch", None)
    # sha256sum says the same without PBO: the first checksum stays the reference.
    assert subprocess.run(["sha256sum", "-c", f"{name}.sha256"], cwd=dump, capture_output=True, check=False).returncode == 1


@real
def test_a_well_compressed_file_that_is_no_backup(disks, dump):
    for name in (f"{VM}.vma.zst", f"{CT}.tar.zst"):
        (dump / name).write_bytes(compressed(b"not an archive at all" * 5000))
        result = check(disks, name, job=name)
        assert (result["result"], result["code"]) == ("damaged", "archive_invalid")


@real
def test_a_read_error_of_the_disk_is_not_an_archive_error(tmp_path, monkeypatch, tools):
    path = tmp_path / "file"
    path.write_bytes(ct_backup())
    pread = os.pread

    def failing(descriptor, size, offset):
        if offset:
            raise OSError(errno.EIO, "Input/output error")
        return pread(descriptor, size, offset)

    monkeypatch.setattr(os, "pread", failing)
    descriptor = os.open(path, os.O_RDONLY)
    try:
        result = verify_dump.read_back(descriptor, "tar", True, lambda _done: None)
    finally:
        os.close(descriptor)
    assert (result["result"], result["code"], result["bytes"]) == ("read_error", "disk_read_error", verify_dump.BLOCK)


@real
def test_a_file_replaced_or_written_while_it_is_read(disks, dump, tmp_path, monkeypatch):
    name = f"{CT}.tar.zst"
    data = ct_backup()
    (dump / name).write_bytes(data)
    follow = disks._follow_check

    def replaced(*args):
        other = dump / "other"
        other.write_bytes(data)
        other.replace(dump / name)
        follow(*args)

    monkeypatch.setattr(disks, "_follow_check", replaced)
    result = check(disks, name)
    assert (result["result"], result["code"], result["sha256"]) == ("unverified", "file_changed", None)
    assert not (dump / f"{name}.sha256").exists()

    descriptor = os.open(dump / name, os.O_RDWR)
    try:
        assert verify_dump.read_back(descriptor, "tar", False, lambda _done: os.pwrite(descriptor, b"x", 0))["code"] == "file_changed"
    finally:
        os.close(descriptor)


@pytest.fixture
def slow(tools):
    """A reading that does not end by itself: `tar` never reads."""
    program = tools / "tar"
    program.write_text("#!/bin/sh\nexec sleep 60\n", encoding="utf-8")
    program.chmod(0o755)


def wait(condition, seconds=10):
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, "still waiting"
        time.sleep(0.05)


@real
def test_the_reading_is_followed_cancelled_and_alone(host, disks, dump, slow):
    name = f"{CT}.tar.zst"
    (dump / name).write_bytes(ct_backup())
    disks._background = True
    assert check(disks, name)["status"] == "running"
    child = disks._checker
    assert check(disks, name)["total"] == (dump / name).stat().st_size
    assert refused(lambda: check(disks, name, job="other")) == "verify_busy"
    assert disks.cancel_verify("other") == {"ok": True, "cancelled": False}
    assert disks.cancel_verify("run-1-1") == {"ok": True, "cancelled": True}
    assert child.poll() is not None
    assert check(disks, name)["status"] == "cancelled"
    assert not (dump / f"{name}.sha256").exists()


@real
def test_a_killed_reading_says_nothing_about_the_backup(disks, dump, slow):
    """The agent stopped during a verification: systemd kills the program too."""
    name = f"{CT}.tar.zst"
    (dump / name).write_bytes(ct_backup())
    disks._background = True
    first = check(disks, name)
    disks._stop_check(disks._checker)
    wait(lambda: check(disks, name)["status"] == "done")
    result = check(disks, name)
    assert (result["result"], result["code"]) == ("unverified", "test_interrupted")
    # Another agent process knows nothing of this job: it reads again.
    again = FakeDisks(disks.host, background=True)
    assert again.verify(SERIAL, ENCRYPTED, job="run-1-1", name=name)["started"] != first["started"]
    again.cancel_verify("run-1-1")


@real
def test_a_disk_pulled_out_during_the_reading(host, disks, dump, monkeypatch):
    name = f"{CT}.tar.zst"
    (dump / name).write_bytes(ct_backup()[:1000])
    follow = disks._follow_check
    monkeypatch.setattr(disks, "_follow_check", lambda *args: (host.pull(), follow(*args)))
    result = check(disks, name)
    assert (result["result"], result["code"]) == ("unverified", "disk_gone")


@real
def test_what_is_refused(host, disks, dump, tmp_path):
    name = f"{VM}.vma.zst"
    outside = tmp_path / "secret"
    outside.write_text("x", encoding="utf-8")
    assert refused(lambda: check(disks, name)) == "file_missing"
    (dump / name).symlink_to(outside)
    assert refused(lambda: check(disks, name)) == "file_missing"
    (dump / name).unlink()
    (dump / name).mkdir()
    assert refused(lambda: check(disks, name)) == "file_missing"
    for wrong in ("../secret", f"{VM}.vma", "holiday.jpg"):
        assert refused(lambda wrong=wrong: check(disks, wrong)) == "file_refused"
    (dump / name).rmdir()
    (dump / name).write_bytes(b"x")
    host.missing.add("vma")
    with pytest.raises(DirectDiskError) as caught:
        check(disks, name)
    assert (caught.value.error_code, caught.value.params) == ("tool_missing", {"tool": "vma", "package": "pve-qemu-kvm"})
    # Comparing a checksum needs no program.
    assert check(disks, name, sha256=hashlib.sha256(b"x").hexdigest())["result"] == "ok"
    other = Volume("44444444-4444-4444-8444-444444444444", FS_UUID, LUKS_UUID)
    assert refused(lambda: disks.verify(SERIAL, other, job="x", name=name, sha256="0" * 64)) == "volume_missing"


@real
def test_small_files_go_only_without_their_backup(disks, dump):
    log, note = f"{VM}.log", f"{VM}.vma.zst.sha256"
    for name in (log, note, f"{VM}.vma.zst"):
        (dump / name).write_text("x", encoding="utf-8")
    for name in (log, note):
        assert refused(lambda name=name: disks.clean_dump(SERIAL, ENCRYPTED, upid=UPID, names=[name])) == "file_refused"
    (dump / f"{VM}.vma.zst").unlink()
    assert disks.clean_dump(SERIAL, ENCRYPTED, upid=UPID, names=[log, note])["removed"] == [log, note]


def test_the_routes(host, monkeypatch):
    disks = FakeDisks(host)
    monkeypatch.setattr(direct_disk, "disks", disks)
    monkeypatch.setitem(server.app.dependency_overrides, server.get_settings, lambda: server.AgentSettings(server_token="t" * 32, role="host"))
    client = TestClient(server.app, raise_server_exceptions=False)
    body = {"serial": SERIAL, "volume": {"partuuid": PARTUUID, "fs_uuid": FS_UUID, "luks_uuid": LUKS_UUID}, "job": "j", "name": "../etc/passwd"}
    head = {"X-Agent-Token": "t" * 32}
    answer = client.post("/direct-disk/verify", json=body, headers=head)
    assert (answer.status_code, answer.json()["error_code"]) == (409, "file_refused")
    assert client.post("/direct-disk/verify", json={**body, "sha256": "zz"}, headers=head).status_code == 422
    assert client.post("/direct-disk/verify", json=body).status_code == 401
    assert client.post("/direct-disk/verify-cancel", json={"job": "j"}, headers=head).json() == {"ok": True, "cancelled": False}
    assert client.post("/direct-disk/verify-cancel", json={"job": "j"}).status_code == 401
