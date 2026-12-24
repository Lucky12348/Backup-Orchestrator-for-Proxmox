"""Unfinished vzdump files: which names are accepted, and what is never removed.

Everything on the disk but the exact temporary file of the task must survive."""

from __future__ import annotations

import os
import sys
import time
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent))

from agent import direct_disk, server  # noqa: E402
from agent.direct_disk import DirectDiskError, disk_key  # noqa: E402
from agent.dump_files import Task, is_alive, is_unfinished_name, parse_task  # noqa: E402
from direct_fake import ENCRYPTED, FS_UUID, KEY, LUKS_UUID, PARTUUID, RECOVERY, SERIAL, FakeDisks, Host  # noqa: E402

START = int(datetime(2026, 12, 24, 10, 0, 0).timestamp())
UPID = f"UPID:pve1:0000ABCD:00012345:{START:08X}:vzdump:100:pbo@pve!pbo:"
STEM = "vzdump-qemu-100-2026_12_24-10_00_03"
posix = pytest.mark.skipif(os.name != "posix", reason="files are opened relative to a directory")


def upid(vmid: str = "100", start: int = START) -> str:
    return f"UPID:pve1:0000ABCD:00012345:{start:08X}:vzdump:{vmid}:pbo@pve!pbo:"


def test_the_task_is_read_from_its_upid():
    assert parse_task(UPID) == Task(pid=0xABCD, pstart=0x12345, started_at=START, vmid="100")
    for wrong in (
        "",
        UPID[:-1],
        UPID + "x",
        UPID.replace("vzdump", "qmstart"),
        UPID.replace(":100:", "::"),  # a task for several machines
        UPID.replace(":100:", ":../1:"),
        UPID.replace("pve1", "../pve1"),
        UPID + "\n",
    ):
        assert parse_task(wrong) is None, wrong


def test_a_task_is_over_only_when_its_own_process_is_gone():
    task = parse_task(UPID)
    line = "43981 (task (x) R 1) {state} 1 " + " ".join("0" for _ in range(17)) + " {start} 0 0"
    assert is_alive(task, line.format(state="S", start=0x12345))
    assert not is_alive(task, line.format(state="S", start=999)), "another process with the same number"
    assert not is_alive(task, line.format(state="Z", start=0x12345))
    assert not is_alive(task, None) and not is_alive(task, "garbage")


@pytest.mark.parametrize("name", [f"{STEM}.vma.dat", f"{STEM}.tmp", "vzdump-lxc-100-2026_12_24-10_00_00.tar.dat", "vzdump-lxc-100-2026_12_24-10_00_00.tmp"])
def test_accepted_names(name):
    assert is_unfinished_name(name, parse_task(UPID))


@pytest.mark.parametrize(
    "name",
    [
        # Finished backups and what goes with them.
        f"{STEM}.vma.zst",
        f"{STEM}.vma",
        f"{STEM}.log",
        f"{STEM}.vma.zst.notes",
        f"{STEM}.vma.zst.protected",
        "vzdump-lxc-100-2026_12_24-10_00_00.tar.zst",
        # Another machine, an older task, a kind that does not write this.
        "vzdump-qemu-101-2026_12_24-10_00_03.vma.dat",
        "vzdump-qemu-1000-2026_12_24-10_00_03.vma.dat",
        "vzdump-qemu-100-2026_12_23-10_00_03.vma.dat",
        "vzdump-qemu-100-2026_12_24-10_00_03.tar.dat",
        "vzdump-lxc-100-2026_12_24-10_00_03.vma.dat",
        # Paths and other traps.
        f"../dump/{STEM}.vma.dat",
        f"/mnt/pbo/x/dump/{STEM}.vma.dat",
        f"./{STEM}.tmp",
        f"{STEM}.tmp/",
        f"{STEM}.tmp/..",
        f"{STEM}.vma.dat\n",
        f"{STEM}.vma.dat\0",
        f" {STEM}.vma.dat",
        f"{STEM}*",
        "vzdump-qemu-100-*.vma.dat",
        "*",
        ".",
        "..",
        "",
        "vzdump-qemu-100-2026_13_24-10_00_03.vma.dat",
        "vzdump-qemu-100-2026_12_24-25_00_03.vma.dat",
        "vzdump-qemu-١٠٠-2026_12_24-10_00_03.vma.dat",
    ],
)
def test_refused_names(name):
    assert not is_unfinished_name(name, parse_task(UPID))


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="needs tzset")
def test_the_hour_that_exists_twice_is_read_both_ways(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Paris")
    time.tzset()
    try:
        second = 1792890000 + 1800  # 2026-10-25 02:30 CET, after 02:30 CEST one hour earlier
        assert time.localtime(second)[2:5] == (25, 2, 30)
        name = "vzdump-qemu-100-2026_10_25-02_30_01.vma.dat"
        assert is_unfinished_name(name, parse_task(upid(start=second)))
        assert is_unfinished_name(name, parse_task(upid(start=second - 3600)))
        assert not is_unfinished_name(name, parse_task(upid(start=second + 3600)))
    finally:
        monkeypatch.undo()
        time.tzset()


# --- on a mounted disk -----------------------------------------------------------------


@pytest.fixture
def host(tmp_path):
    return Host(tmp_path)


@pytest.fixture
def disks(host):
    disks = FakeDisks(host)
    disks.prepare(SERIAL, ENCRYPTED, key=KEY, recovery_key=RECOVERY)
    result = disks.mount(SERIAL, ENCRYPTED, key=KEY)
    assert result["operation"]["status"] == "done", result
    return disks


@pytest.fixture
def dump(host, disks):
    return host.root / "proc/1/root/mnt/pbo" / disk_key(SERIAL) / "dump"


def code(action) -> str:
    with pytest.raises(DirectDiskError) as caught:
        action()
    return caught.value.error_code


@posix
def test_only_the_file_of_the_task_goes(disks, dump):
    keep = [
        f"{STEM}.log",
        "vzdump-qemu-100-2026_12_20-10_00_00.vma.zst",
        "vzdump-qemu-100-2026_12_24-09_00_00.vma.dat",  # unfinished too, but of someone else
        "vzdump-qemu-101-2026_12_24-10_00_03.vma.dat",
        "notes.txt",
    ]
    for name in (*keep, f"{STEM}.vma.dat"):
        (dump / name).write_text("x", encoding="utf-8")
    (dump / f"{STEM}.tmp" / "rootfs").mkdir(parents=True)
    outside = dump.parent / "precious"
    outside.write_text("kept", encoding="utf-8")
    (dump / f"{STEM}.tmp" / "rootfs" / "link").symlink_to(outside)
    names = [f"{STEM}.vma.dat", f"{STEM}.tmp"]
    assert disks.clean_dump(SERIAL, ENCRYPTED, upid=UPID, names=names) == {"ok": True, "removed": names}
    assert sorted(entry.name for entry in dump.iterdir()) == sorted(keep)
    assert outside.read_text(encoding="utf-8") == "kept"
    assert disks.clean_dump(SERIAL, ENCRYPTED, upid=UPID, names=names)["removed"] == [], "already gone: not an error"


@posix
def test_links_and_wrong_kinds_are_refused(disks, dump):
    target = dump / "vzdump-qemu-100-2026_12_20-10_00_00.vma.zst"
    target.write_text("a finished backup", encoding="utf-8")
    link = dump / f"{STEM}.vma.dat"
    link.symlink_to(target)
    assert code(lambda: disks.clean_dump(SERIAL, ENCRYPTED, upid=UPID, names=[link.name])) == "file_refused"
    folder = dump / f"{STEM}.tmp"
    folder.symlink_to(dump.parent, target_is_directory=True)
    assert code(lambda: disks.clean_dump(SERIAL, ENCRYPTED, upid=UPID, names=[folder.name])) == "file_refused"
    assert link.is_symlink() and folder.is_symlink() and target.exists()


@posix
def test_dump_itself_must_be_a_real_folder_of_the_disk(host, disks, dump):
    name = f"{STEM}.vma.dat"
    (dump / name).write_text("x", encoding="utf-8")
    host.folder_devno = "8:1"
    assert code(lambda: disks.clean_dump(SERIAL, ENCRYPTED, upid=UPID, names=[name])) == "mountpoint_unsafe"
    host.folder_devno = None
    elsewhere = dump.parent / "elsewhere"
    dump.rename(elsewhere)
    dump.symlink_to(elsewhere, target_is_directory=True)
    assert code(lambda: disks.clean_dump(SERIAL, ENCRYPTED, upid=UPID, names=[name])) == "mountpoint_unsafe"
    assert (elsewhere / name).exists()


@posix
def test_nothing_is_removed_while_the_task_or_a_program_may_still_write(host, disks, dump):
    name = f"{STEM}.vma.dat"
    (dump / name).write_text("x", encoding="utf-8")
    host.write("proc/43981/stat", "43981 (task UPID:pve1) S 1 " + "0 " * 17 + f"{0x12345} 0")
    assert code(lambda: disks.clean_dump(SERIAL, ENCRYPTED, upid=UPID, names=[name])) == "task_running"
    host.write("proc/43981/stat", "43981 (bash) S 1 " + "0 " * 17 + "77 0")
    host.users = [{"pid": 12, "name": "kvm"}]
    assert code(lambda: disks.clean_dump(SERIAL, ENCRYPTED, upid=UPID, names=[name])) == "disk_in_use"
    assert (dump / name).exists()
    host.users = []
    assert disks.clean_dump(SERIAL, ENCRYPTED, upid=UPID, names=[name])["removed"] == [name]


def test_refusals_before_the_disk_is_even_read(host, disks):
    host.commands.clear()
    for names in ([f"{STEM}.vma.zst"], [f"{STEM}.vma.dat", "../x"]):
        assert code(lambda names=names: disks.clean_dump(SERIAL, ENCRYPTED, upid=UPID, names=names)) == "file_refused"
    assert code(lambda: disks.clean_dump(SERIAL, ENCRYPTED, upid="UPID:x", names=[f"{STEM}.vma.dat"])) == "task_invalid"
    assert host.commands == []


def test_not_the_volume_of_pbo_or_not_mounted(host, disks):
    names = [f"{STEM}.vma.dat"]
    other = direct_disk.Volume("44444444-4444-4444-8444-444444444444", FS_UUID, LUKS_UUID)
    assert code(lambda: disks.clean_dump(SERIAL, other, upid=UPID, names=names)) == "volume_missing"
    disks.unmount(SERIAL)
    assert code(lambda: disks.clean_dump(SERIAL, ENCRYPTED, upid=UPID, names=names)) == "mount_not_visible"
    host.pull()
    assert code(lambda: disks.clean_dump(SERIAL, ENCRYPTED, upid=UPID, names=names)) == "disk_absent"


def test_the_route_answers_with_a_code_and_checks_its_body(host, disks, monkeypatch):
    monkeypatch.setattr(direct_disk, "disks", disks)
    monkeypatch.setitem(server.app.dependency_overrides, server.get_settings, lambda: server.AgentSettings(server_token="t" * 32, role="host"))
    client = TestClient(server.app, raise_server_exceptions=False)
    body = {"serial": SERIAL, "volume": {"partuuid": PARTUUID, "fs_uuid": FS_UUID, "luks_uuid": LUKS_UUID}, "upid": UPID, "names": ["../etc/passwd"]}

    def post(**changes):
        return client.post("/direct-disk/clean-dump", json={**body, **changes}, headers={"X-Agent-Token": "t" * 32})

    refused = post()
    assert refused.status_code == 409 and refused.json()["error_code"] == "file_refused"
    assert "passwd" not in refused.text
    for wrong in ({"names": []}, {"names": ["x"] * 13}, {"names": ["x" * 101]}, {"volume": {}}, {"upid": ""}):
        assert post(**wrong).status_code == 422
    assert client.post("/direct-disk/clean-dump", json=body).status_code == 401
