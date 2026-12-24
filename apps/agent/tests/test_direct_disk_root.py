"""Mode "direct" for real: a loop device, GPT, LUKS2, ext4, systemd.

Needs root, systemd as PID 1, loop devices and device-mapper: skipped otherwise.
CI runs it with sudo and PBO_REQUIRE_DIRECT_DISK=1 (a skip is then a failure).

Only the identity of the disk is made up, since a loop device has neither a
serial number nor a USB port; every command runs for real."""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import textwrap
import time
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

import vma_standin  # noqa: E402
from agent.direct_disk import DirectDiskError, DirectDisks, Paths, Volume, disk_key  # noqa: E402

TOOLS = ("losetup", "sfdisk", "wipefs", "blkid", "lsblk", "cryptsetup", "mkfs.ext4", "debugfs", "systemd-mount", "systemd-run", "udevadm", "zstd", "tar", "filefrag")
KEY = "0f" * 32
RECOVERY = "ABCDE-FGHJK-MNPQR-STVWX-YZ012-34567-89ABC-DEFGH"
NEW_RECOVERY = "ZZZZZ-FGHJK-MNPQR-STVWX-YZ012-34567-89ABC-DEFGH"
SIZE = 1536 * 1024**2


def _missing() -> str | None:
    if os.name != "posix" or os.geteuid() != 0:
        return "needs root"
    absent = [tool for tool in TOOLS if shutil.which(tool) is None]
    if absent:
        return f"missing: {', '.join(absent)}"
    if not Path("/run/systemd/system").is_dir():
        return "systemd is not PID 1"
    if not Path("/dev/mapper/control").exists() or not Path("/dev/loop-control").exists():
        return "no loop devices or device-mapper"
    return None


REASON = _missing()
if REASON and os.environ.get("PBO_REQUIRE_DIRECT_DISK") == "1":
    raise RuntimeError(f"The direct mode tests must run here: {REASON}")
pytestmark = pytest.mark.skipif(REASON is not None, reason=REASON or "")


class LoopDisks(DirectDisks):
    """Presents one loop device as a USB disk with a serial number."""

    def __init__(self, device: str, serial: str, root: Path) -> None:
        for folder in ("pve/qemu-server", "pve/lxc"):
            (root / folder).mkdir(parents=True, exist_ok=True)
        super().__init__(paths=Paths(pve=root / "pve", state=root / "state"), background=False, spin_down=lambda _path: {})
        self.device, self.serial = device, serial

    def _inventory(self):
        nodes = [node for node in super()._inventory() if node["path"] == self.device]
        return [{**node, "type": "disk", "kname": "sd-test", "serial": self.serial} for node in nodes]

    def _usb(self, _name):
        return {"port_id": "2-3", "vendor_id": "1058", "product_id": "25a3"}

    def _udev(self, _name):
        return {}


def sh(*argv: str, **kwargs) -> str:
    done = subprocess.run(argv, capture_output=True, text=True, check=False, timeout=300, **kwargs)
    assert done.returncode == 0, f"{argv}: {done.stderr or done.stdout}"
    return done.stdout.strip()


def attach(image: Path) -> str:
    device = sh("losetup", "--find", "--show", "--partscan", str(image))
    sh("udevadm", "settle", "--timeout=10")
    return device


def host_mounts() -> str:
    return Path("/proc/1/mountinfo").read_text(encoding="utf-8")


@pytest.fixture
def disk(tmp_path):
    image = tmp_path / "disk.img"
    with open(image, "wb") as handle:
        handle.truncate(SIZE)
    serial = f"PBOTEST{uuid.uuid4().hex[:10].upper()}"
    device = attach(image)
    disks = LoopDisks(device, serial, tmp_path)
    disks.image = image
    yield disks
    path = f"/mnt/pbo/{disk_key(serial)}"
    subprocess.run(["umount", "-l", path], capture_output=True, check=False)
    subprocess.run(["cryptsetup", "close", f"pbo-{disk_key(serial)}"], capture_output=True, check=False)
    subprocess.run(["losetup", "-d", disks.device], capture_output=True, check=False)
    subprocess.run(["chattr", "-i", path], capture_output=True, check=False)
    subprocess.run(["rmdir", path], capture_output=True, check=False)


def new_volume(encrypted: bool) -> Volume:
    return Volume(str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4()) if encrypted else None)


def told(operation: dict) -> str:
    """What the operation says, the detail of systemd on its own lines."""
    params = operation.get("params") or {}
    others = {key: value for key, value in params.items() if key != "detail"}
    return f"{operation.get('error_code')} at step {operation.get('step')}: {operation.get('message')} {others}\n{params.get('detail', '')}"


def done(result: dict) -> dict:
    assert result["operation"]["status"] == "done", told(result["operation"])
    return result["operation"]["result"]


def failed(result: dict) -> str:
    assert result["operation"]["status"] == "failed", result["operation"]
    print(told(result["operation"]))  # shown by pytest when it is not the expected failure
    return result["operation"]["error_code"]


@pytest.mark.parametrize("encrypted", [True, False], ids=["LUKS2", "clear"])
def test_a_whole_life(disk, encrypted):
    volume = new_volume(encrypted)
    key = KEY if encrypted else None
    path = Path(f"/mnt/pbo/{disk_key(disk.serial)}")

    empty = disk.state(disk.serial, volume, describe=True)
    assert empty["refusals"] == [] and empty["content"]["empty"], empty

    assert done(disk.prepare(disk.serial, volume, key=key, recovery_key=RECOVERY if encrypted else None)) == {"recovery_set": encrypted}
    assert disk.state(disk.serial, volume)["volume_found"]
    done(disk.mount(disk.serial, volume, key=key))
    state = disk.state(disk.serial, volume)
    assert state["mounted"] and state["usage"]["total_bytes"] > 0
    assert {"nodev", "nosuid", "noexec"} <= set(state["options"])
    assert str(path) in host_mounts() and (path / "dump").is_dir()
    (path / "dump" / "file").write_text("kept", encoding="utf-8")

    # In use: named, never forced.
    with open(path / "dump" / "file", encoding="utf-8"):
        user = subprocess.Popen(["sleep", "60"], cwd=path / "dump")
        time.sleep(0.3)
        busy = disk.unmount(disk.serial)["operation"]
        user.kill()
        user.wait()
    assert busy["error_code"] == "disk_in_use"
    assert {"pid": user.pid, "name": "sleep"} in busy["params"]["users"]
    assert str(path) in host_mounts()

    done(disk.unmount(disk.serial))
    assert str(path) not in host_mounts()
    assert not Path(f"/dev/mapper/pbo-{disk_key(disk.serial)}").exists()
    # Nothing can write on the system disk while the backup disk is away.
    if "i" in subprocess.run(["lsattr", "-d", str(path)], capture_output=True, text=True, check=False).stdout.split(" ")[0]:
        with pytest.raises(OSError):
            (path / "stray").write_text("x", encoding="utf-8")

    # Preparing again with the same identifiers keeps the data.
    done(disk.prepare(disk.serial, volume, key=key))
    done(disk.mount(disk.serial, volume, key=key))
    assert (path / "dump" / "file").read_text(encoding="utf-8") == "kept"
    done(disk.unmount(disk.serial))


def test_an_encrypted_disk_opens_without_pbo_with_the_recovery_key(disk, tmp_path):
    """The procedure of docs/DIRECT_MODE.md, before and after a new recovery key."""
    volume = new_volume(True)
    done(disk.prepare(disk.serial, volume, key=KEY, recovery_key=RECOVERY))
    partition = disk.find(disk.serial).partition(volume.partuuid)["path"]

    def opens(passphrase: str) -> bool:
        command = ["cryptsetup", "open", "--test-passphrase", partition]
        return subprocess.run(command, input=passphrase + "\n", text=True, capture_output=True, check=False).returncode == 0

    assert opens(RECOVERY) and not opens(NEW_RECOVERY)
    done(disk.replace_recovery_key(disk.serial, volume, key=KEY, recovery_key=NEW_RECOVERY))
    assert opens(NEW_RECOVERY) and not opens(RECOVERY)
    assert disk._key_slots(partition) == [0, 2]
    assert failed(disk.mount(disk.serial, volume, key="ee" * 32)) == "key_rejected"

    target = tmp_path / "by-hand"
    target.mkdir()
    sh("cryptsetup", "open", partition, "pbo-by-hand", input=NEW_RECOVERY + "\n")
    try:
        sh("mount", "-o", "ro", "/dev/mapper/pbo-by-hand", str(target))
        sh("umount", str(target))
    finally:
        sh("cryptsetup", "close", "pbo-by-hand")


def test_data_is_described_and_an_old_datastore_is_recognised(disk, tmp_path):
    sh("sfdisk", "--quiet", disk.device, input="label: gpt\nstart=1MiB, name=old\n")
    sh("udevadm", "settle", "--timeout=10")
    sh("mkfs.ext4", "-q", "-L", "ARCHIVE", f"{disk.device}p1")
    folder = tmp_path / "old"
    folder.mkdir()
    sh("mount", f"{disk.device}p1", str(folder))
    volume = new_volume(True)
    try:
        with pytest.raises(DirectDiskError) as caught:
            disk.prepare(disk.serial, volume, key=KEY, erase="0" * 64)
        assert caught.value.error_code == "mounted"
        (folder / "rotation-a" / ".chunks").mkdir(parents=True)
    finally:
        sh("umount", str(folder))
    sh("udevadm", "settle", "--timeout=10")
    with pytest.raises(DirectDiskError) as caught:
        disk.prepare(disk.serial, volume, key=KEY)
    assert caught.value.error_code == "disk_has_data"
    content = caught.value.params["content"]
    assert content["pbs_datastore"] and content["items"][0]["label"] == "ARCHIVE"
    done(disk.prepare(disk.serial, volume, key=KEY, erase=content["content_id"]))


def test_unknown_bytes_and_swap(disk):
    with open(disk.device, "r+b") as device:
        device.write(b"not a filesystem")
    content = disk.state(disk.serial, describe=True)["content"]
    assert [item["kind"] for item in content["items"]] == ["unknown"]
    sh("mkswap", disk.device)
    codes = [item["code"] for item in disk.state(disk.serial, describe=True)["refusals"]]
    assert "swap" in codes


class ScsiDisk:
    """A SCSI disk of the kernel (LIO, tcm_loop) that can really be pulled out."""

    CONFIG = Path("/sys/kernel/config/target")

    def __init__(self, image: Path, serial: str) -> None:
        self.serial = serial
        self.core = self.CONFIG / "core" / "fileio_77" / "pbo"
        self.fabric = self.CONFIG / "loopback" / "naa.50014051b2c3d4e5"
        self.lun = self.fabric / "tpgt_1" / "lun" / "lun_0"
        before = self._hosts()
        self.core.mkdir(parents=True)
        (self.core / "control").write_text(f"fd_dev_name={image},fd_dev_size={SIZE}")
        (self.core / "enable").write_text("1")
        (self.core / "wwn" / "vpd_unit_serial").write_text(serial)
        self.lun.mkdir(parents=True)
        (self.fabric / "tpgt_1" / "nexus").write_text("naa.50014051b2c3d4e6")
        (self.lun / "pbo").symlink_to(self.core)
        self.host = (self._hosts() - before).pop()
        self.name = self._wait()

    @staticmethod
    def _hosts() -> set[str]:
        return {entry.name for entry in Path("/sys/class/scsi_host").iterdir()}

    def _disks(self) -> set[str]:
        return {entry.name for entry in Path("/sys/block").iterdir() if f"/{self.host}/" in os.path.realpath(entry)}

    def _wait(self) -> str:
        for _ in range(50):
            sh("udevadm", "settle", "--timeout=10")
            for name in self._disks():
                if self.serial in sh("lsblk", "-dno", "SERIAL", f"/dev/{name}"):  # udev has seen it
                    return name
            time.sleep(0.2)
        raise AssertionError("the SCSI disk did not appear")

    def pull(self) -> None:
        Path(f"/sys/block/{self.name}/device/delete").write_text("1")
        sh("udevadm", "settle", "--timeout=10")

    def plug(self) -> None:
        Path(f"/sys/class/scsi_host/{self.host}/scan").write_text("- - -")
        self.name = self._wait()

    def remove(self) -> None:
        (self.lun / "pbo").unlink()
        for folder in (self.lun, self.fabric / "tpgt_1", self.fabric, self.core, self.core.parent):
            folder.rmdir()


@pytest.mark.parametrize("encrypted", [True, False], ids=["LUKS2", "clear"])
def test_a_disk_really_pulled_out_leaves_nothing_behind(tmp_path, encrypted):
    """The disk leaves the bus while it is mounted and a file is open on it."""
    if not Path("/sys/module/tcm_loop").is_dir() or not Path("/sys/module/target_core_file").is_dir():
        pytest.skip("needs: modprobe target_core_file tcm_loop")
    image = tmp_path / "disk.img"
    with open(image, "wb") as handle:
        handle.truncate(SIZE)
    serial = f"PBOSCSI{uuid.uuid4().hex[:10].upper()}"
    disk = ScsiDisk(image, serial)
    path = f"/mnt/pbo/{disk_key(serial)}"

    class Disks(LoopDisks):
        """Found by its real serial number; only the USB port is made up."""

        def _inventory(self):
            return DirectDisks._inventory(self)

        def _udev(self, name):
            return DirectDisks._udev(self, name)

    disks = Disks("", serial, tmp_path)
    volume = new_volume(encrypted)
    key = KEY if encrypted else None
    try:
        done(disks.prepare(serial, volume, key=key))
        done(disks.mount(serial, volume, key=key))
        with open(f"{path}/dump/open", "w", encoding="utf-8") as handle:
            handle.write("being written")
            handle.flush()
            disk.pull()
            state = disks.state(serial, volume)
            assert state["dead"] and not state["present"] and not state["mounted"], state
            assert done(disks.unmount(serial)) == {"pulled": True}
            assert path not in host_mounts()
            try:
                handle.truncate(0)
            except OSError:
                pass
        # The last file is closed: the kernel drops the encrypted volume by itself.
        for _ in range(50):
            if not disks.state(serial, volume)["dead"]:
                break
            time.sleep(0.2)
        assert disks.state(serial, volume)["dead"] is False
        assert disks._mapping(f"pbo-{disk_key(serial)}") is None

        # Pulled out again while mounted, then plugged back: mounting cleans first.
        disk.plug()
        done(disks.mount(serial, volume, key=key))
        disk.pull()
        disk.plug()
        # Without encryption, systemd unmounts by itself when the device goes.
        assert disks.state(serial, volume)["dead"] is encrypted
        done(disks.mount(serial, volume, key=key))
        assert host_mounts().count(f" {path} ") == 1
        assert (Path(path) / "dump").is_dir()
        done(disks.unmount(serial))
    finally:
        subprocess.run(["umount", "-l", path], capture_output=True, check=False)
        subprocess.run(["cryptsetup", "close", f"pbo-{disk_key(serial)}"], capture_output=True, check=False)
        disk.remove()
        subprocess.run(["chattr", "-i", path], capture_output=True, check=False)
        subprocess.run(["rmdir", path], capture_output=True, check=False)


SERVICE_SCRIPT = """
import json, os, subprocess, sys
sys.path[:0] = {paths!r}
from pathlib import Path
from agent.direct_disk import Volume
from test_direct_disk_root import LoopDisks

private = os.readlink("/proc/self/ns/mnt") != os.readlink("/proc/1/ns/mnt")
# Negative control: what a mount made by the service itself gives.
os.makedirs({control!r}, exist_ok=True)
subprocess.run(["mount", "-t", "tmpfs", "tmpfs", {control!r}], check=True)
seen_here = {control!r} in Path("/proc/self/mountinfo").read_text()
seen_by_host = {control!r} in Path("/proc/1/mountinfo").read_text()
subprocess.run(["umount", {control!r}], check=True)

disks = LoopDisks({device!r}, {serial!r}, Path({root!r}))
result = disks.mount({serial!r}, Volume(*{volume!r}))
print(json.dumps({{"private": private, "control": [seen_here, seen_by_host], "operation": result["operation"]}}))
"""


def test_a_mount_from_a_private_tmp_service_is_visible_to_the_host(disk, tmp_path):
    """The proof asked of this phase: the code runs inside a service with
    PrivateTmp=yes and NoNewPrivileges=yes like pbo-agent.service, and the
    result is read from this process, which lives in the namespace of the host.

    The negative control shows why it matters: in the same service, a plain
    `mount` succeeds and the host sees nothing."""
    volume = new_volume(False)
    done(disk.prepare(disk.serial, volume))
    path = f"/mnt/pbo/{disk_key(disk.serial)}"
    source = str(Path(__file__).resolve().parents[1] / "src")
    script = textwrap.dedent(SERVICE_SCRIPT).format(
        paths=[source, str(Path(__file__).parent), *[entry for entry in sys.path if entry]],
        control="/mnt/pbo-control",
        device=disk.device,
        serial=disk.serial,
        root=str(tmp_path),
        volume=(volume.partuuid, volume.fs_uuid, volume.luks_uuid),
    )
    runner = Path("/var/lib/pbo-direct-test.py")  # /tmp is private in the service
    runner.write_text(script, encoding="utf-8")
    try:
        command = ["systemd-run", "--quiet", "--wait", "--pipe", "--collect", "-p", "PrivateTmp=yes", "-p", "NoNewPrivileges=yes"]
        output = sh(*command, "-p", f"BindPaths={tmp_path}", sys.executable, str(runner))
    finally:
        runner.unlink()
        shutil.rmtree("/mnt/pbo-control", ignore_errors=True)
    report = json.loads(output.splitlines()[-1])
    assert report["private"] is True
    assert report["control"] == [True, False]
    assert report["operation"]["status"] == "done", told(report["operation"])

    assert os.readlink("/proc/self/ns/mnt") == os.readlink("/proc/1/ns/mnt")
    assert os.path.ismount(path)
    assert f" {path} " in host_mounts()
    done(disk.unmount(disk.serial))
    assert not os.path.ismount(path)


@pytest.fixture
def separate_mnt(tmp_path):
    """/mnt on a filesystem of its own, declared to systemd as fstab does; `start`
    says which units it needs. The host of the tests must have a plain /mnt."""
    units = Path("/run/systemd/system")
    if os.path.ismount("/mnt") or sh("systemctl", "show", "--property=LoadState", "--value", "mnt.mount") != "not-found":
        message = "this machine already has a separate /mnt"
        if os.environ.get("PBO_REQUIRE_DIRECT_DISK") == "1":
            pytest.fail(message)
        pytest.skip(message)
    image = tmp_path / "mnt.img"
    with open(image, "wb") as handle:
        handle.truncate(64 * 1024**2)
    sh("mkfs.ext4", "-q", "-F", str(image))
    device = attach(image)
    broken = units / "pbo-test-broken.service"

    def declare(*needs: str) -> None:
        broken.write_text("[Service]\nType=oneshot\nExecStart=/bin/false\n", encoding="utf-8")
        lines = "".join(f"Requires={name}\nAfter={name}\n" for name in needs)
        (units / "mnt.mount").write_text(f"[Unit]\n{lines}[Mount]\nWhat={device}\nWhere=/mnt\nType=ext4\n", encoding="utf-8")
        sh("systemctl", "daemon-reload")

    yield declare
    subprocess.run(["umount", "-l", "/mnt"], capture_output=True, check=False)
    (units / "mnt.mount").unlink(missing_ok=True)
    broken.unlink(missing_ok=True)
    subprocess.run(["systemctl", "reset-failed", broken.name, "mnt.mount"], capture_output=True, check=False)
    sh("systemctl", "daemon-reload")
    subprocess.run(["losetup", "-d", device], capture_output=True, check=False)


@pytest.mark.parametrize("needs", [(), ("pbo-test-broken.service",)], ids=["healthy", "mounted although something it needs failed"])
def test_a_separate_mnt_that_is_mounted_works(separate_mnt, disk, needs):
    separate_mnt()
    sh("systemctl", "start", "mnt.mount")
    separate_mnt(*needs)
    volume = new_volume(False)
    done(disk.prepare(disk.serial, volume))
    done(disk.mount(disk.serial, volume))
    path = f"/mnt/pbo/{disk_key(disk.serial)}"
    assert os.path.ismount("/mnt") and os.path.ismount(path) and f" {path} " in host_mounts()
    done(disk.unmount(disk.serial))
    assert not os.path.ismount(path)


def test_a_separate_mnt_that_cannot_be_mounted_is_named(separate_mnt, disk):
    """What systemd-mount only calls "a dependency job failed", and nothing at all with --quiet."""
    separate_mnt("pbo-test-broken.service")
    volume = new_volume(False)
    done(disk.prepare(disk.serial, volume))
    result = disk.mount(disk.serial, volume)
    assert failed(result) == "mount_dependency_failed"
    params = result["operation"]["params"]
    assert params["units"] == ["pbo-test-broken.service"]
    assert "pbo-test-broken.service: ActiveState=failed Result=exit-code" in params["detail"]
    # Repaired: the same request works.
    separate_mnt()
    done(disk.mount(disk.serial, volume))
    done(disk.unmount(disk.serial))


# --- unfinished backups ------------------------------------------------------------


def test_only_the_unfinished_files_of_the_task_are_removed(disk):
    """Mode "direct", on the real encrypted volume: a killed vzdump leaves a
    partial archive and a working directory; everything else stays."""
    volume = new_volume(True)
    done(disk.prepare(disk.serial, volume, key=KEY, recovery_key=RECOVERY))
    done(disk.mount(disk.serial, volume, key=KEY))
    dump = Path(f"/mnt/pbo/{disk_key(disk.serial)}/dump")
    now = time.time()
    stem = "vzdump-qemu-100-" + time.strftime("%Y_%m_%d-%H_%M_%S", time.localtime(now))
    # A real process plays the task: its number and start time are in the UPID.
    archive, work = f"{stem}.vma.dat", f"{stem}.tmp"
    writer = subprocess.Popen(["sleep", "60"], stdout=open(dump / archive, "wb"))
    ticks = Path(f"/proc/{writer.pid}/stat").read_text(encoding="utf-8").rpartition(")")[2].split()[19]
    upid = f"UPID:pve1:{writer.pid:08X}:{int(ticks):08X}:{int(now):08X}:vzdump:100:pbo@pve!pbo:"
    finished = dump / "vzdump-qemu-100-2020_01_01-00_00_00.vma.zst"
    foreign = [finished, dump / "vzdump-qemu-100-2020_01_01-00_00_00.vma.dat", dump / f"{stem}.log", dump / "holiday.jpg"]
    for path in foreign:
        path.write_text("kept", encoding="utf-8")
    (dump / work / "rootfs").mkdir(parents=True)
    (dump / work / "rootfs" / "file").write_text("x", encoding="utf-8")
    (dump / work / "link").symlink_to(finished)

    def clean(*names: str, task: str = upid):
        return disk.clean_dump(disk.serial, volume, upid=task, names=list(names))

    def refused(*names: str, task: str = upid) -> str:
        with pytest.raises(DirectDiskError) as caught:
            clean(*names, task=task)
        return caught.value.error_code

    try:
        assert refused(archive) == "task_running"
        # The task is over, but something it started still writes the file.
        assert refused(archive, task=upid.replace(f"{int(ticks):08X}", "00000001", 1)) == "disk_in_use"
    finally:
        writer.kill()
        writer.wait()
    assert refused(finished.name) == "file_refused"
    link = dump / f"{stem}.link"
    os.rename(dump / archive, link)
    (dump / archive).symlink_to(finished)
    assert refused(archive) == "file_refused"
    os.rename(link, dump / archive)

    assert clean(archive, work)["removed"] == [archive, work]
    assert sorted(dump.iterdir()) == sorted(foreign)
    assert all(path.read_text(encoding="utf-8") == "kept" for path in foreign)
    assert clean(archive, work)["removed"] == []

    done(disk.unmount(disk.serial))
    with pytest.raises(DirectDiskError) as caught:
        clean(archive)
    assert caught.value.error_code == "mount_not_visible"


def test_real_backups_are_read_back_from_the_encrypted_disk(disk, tmp_path, monkeypatch):
    """The three states of a backup on the real volume. `vma` is Proxmox's own when
    it is installed, else a stand-in (vma_standin.py): pve-qemu-kvm is not
    available for the Ubuntu of the CI. zstd and tar are always the real ones."""
    standin = shutil.which("vma") is None
    if standin:
        tools = tmp_path / "tools"
        tools.mkdir()
        vma_standin.install(tools)
        monkeypatch.setenv("PATH", f"{tools}:{os.environ['PATH']}")
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).parents[1] / "src"))
    print("vma:", "stand-in" if standin else "Proxmox")

    volume = new_volume(True)
    done(disk.prepare(disk.serial, volume, key=KEY, recovery_key=RECOVERY))
    done(disk.mount(disk.serial, volume, key=KEY))
    dump = Path(f"/mnt/pbo/{disk_key(disk.serial)}/dump")

    noise = os.urandom(12 * 1024**2)
    raw, config, plain = tmp_path / "disk.raw", tmp_path / "vm.conf", tmp_path / "plain.vma"
    if standin:
        plain.write_bytes(vma_standin.archive(noise))
    else:
        raw.write_bytes(noise)
        config.write_text("name: test\n", encoding="utf-8")
        sh("vma", "create", str(plain), "-c", str(config), f"drive-scsi0={raw}")
    folder = io.BytesIO()
    with tarfile.open(fileobj=folder, mode="w") as tar:
        entry = tarfile.TarInfo("./var/file")
        entry.size = len(noise)
        tar.addfile(entry, io.BytesIO(noise))
    (tmp_path / "plain.tar").write_bytes(folder.getvalue())
    names = {"vzdump-qemu-100-2026_12_24-10_00_03.vma.zst": plain, "vzdump-lxc-101-2026_12_24-10_05_00.tar.zst": tmp_path / "plain.tar"}

    for name, source in names.items():
        sh("zstd", "-q", str(source), "-o", str(dump / name))
        first = disk.verify(disk.serial, volume, job=f"first {name}", name=name)
        assert (first["result"], first["code"]) == ("ok", None), first
        sh("sha256sum", "-c", "--strict", f"{name}.sha256", cwd=dump)
        assert disk.verify(disk.serial, volume, job=f"again {name}", name=name, sha256=first["sha256"])["result"] == "ok"

        # The block changes on the disk itself, behind the memory of the file
        # system: only a real reading of the disk can see it.
        (dump / name).read_bytes()
        extents = [line.split(":") for line in sh("filefrag", "-v", "-b4096", str(dump / name)).splitlines() if line.strip()[:1].isdigit()]
        block = int(extents[0][2].split("..")[0]) + 100
        sh("dd", "if=/dev/urandom", f"of=/dev/mapper/pbo-{disk_key(disk.serial)}", "bs=4096", "count=1", f"seek={block}", "oflag=direct", "conv=notrunc")
        damaged = disk.verify(disk.serial, volume, job=f"changed {name}", name=name, sha256=first["sha256"])
        assert (damaged["result"], damaged["code"]) == ("damaged", "checksum_mismatch"), damaged
        tested = disk.verify(disk.serial, volume, job=f"tested {name}", name=name)
        assert (tested["result"], tested["code"]) == ("damaged", "archive_unreadable"), tested

        with open(dump / name, "r+b") as handle:
            handle.truncate(5 * 1024**2)
        assert disk.verify(disk.serial, volume, job=f"short {name}", name=name)["code"] == "archive_unreadable"

    # Nothing is left open: the disk can go.
    done(disk.unmount(disk.serial))
