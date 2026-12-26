"""Mode "direct": every refusal, every resume, and the keys (agent/direct_disk.py).

The commands are simulated by tests/direct_fake.py. The same operations run on a
real LUKS + ext4 disk in test_direct_disk_root.py (root only)."""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent))

from agent import direct_disk, server  # noqa: E402
from agent.direct_disk import DirectDiskError, Volume, disk_key, is_own_mapping  # noqa: E402
from agent.main import get_exclusion_reason  # noqa: E402
from direct_fake import (  # noqa: E402
    CLEAR,
    ENCRYPTED,
    FS_UUID,
    KEY,
    LUKS_UUID,
    OTHER_RECOVERY,
    PARTUUID,
    RECOVERY,
    SERIAL,
    FakeDisks,
    Host,
)

WRITES = {"sfdisk", "mkfs.ext4", "cryptsetup", "systemd-mount", "chattr"}
MOUNT_PATH = f"/mnt/pbo/{disk_key(SERIAL)}"


@pytest.fixture
def host(tmp_path):
    return Host(tmp_path)


@pytest.fixture
def disks(host):
    return FakeDisks(host)


def operation(result):
    return result["operation"]


def ran(host, *start):
    return [argv for argv in host.commands if argv[: len(start)] == list(start)]


def assert_nothing_written(host):
    for argv in host.commands:
        assert argv[0] not in WRITES and "--all" not in argv, argv


def refused(disks, host, volume=ENCRYPTED, **kwargs):
    with pytest.raises(DirectDiskError) as caught:
        disks.prepare(SERIAL, volume, key=KEY, recovery_key=RECOVERY, **kwargs)
    assert_nothing_written(host)
    return caught.value


def prepared(disks, volume=ENCRYPTED):
    result = operation(disks.prepare(SERIAL, volume, key=KEY, recovery_key=RECOVERY if volume.encrypted else None))
    assert result["status"] == "done", result
    return result


def mounted(disks, volume=ENCRYPTED):
    prepared(disks, volume)
    result = operation(disks.mount(SERIAL, volume, key=KEY))
    assert result["status"] == "done", result


# --- the names --------------------------------------------------------------------


def test_the_names_only_hold_safe_characters():
    for serial in ("WD-WX12A3456789", "../../etc/passwd", "a b;rm -rf /", "Ünïcode-1234", "xyz" * 80):
        key = disk_key(serial)
        assert key.isalnum() and key.isascii() and key == key.lower() and len(key) <= 24


def test_two_serials_never_share_a_name():
    assert disk_key("ABCDEFGHIJKLMNOPQRST1") != disk_key("ABCDEFGHIJKLMNOPQRST2")
    # Spellings of one serial (Proxmox, udev, lsblk) are one disk.
    assert disk_key("WD-WX12A3456789") == disk_key("wx12a3456789") == disk_key("WX12A_3456789")


# --- refusals: no confirmation lifts them -------------------------------------------


def give_reason(host, reason):
    if reason == "not_usb":
        host.unplug_usb("sdb")
    elif reason == "system_disk":
        host.write("proc/1/mountinfo", "25 1 8:17 / / rw - ext4 /dev/sdb1 rw\n")
        host.add_part(fstype="ext4")
    elif reason == "boot_partition":
        host.add_part(fstype="vfat", uuid="ABCD-1234")
        host.write("etc/kernel/proxmox-boot-uuids", "abcd-1234\n")
    elif reason == "mounted":
        host.add_part(fstype="ext4")
        host.add_mount("90 25 8:17 / /media/usb rw - ext4 /dev/sdb1 rw")
    elif reason == "mounted_btrfs":  # btrfs mounts carry an anonymous device number
        host.add_part(fstype="btrfs")
        host.add_mount("90 25 0:52 / /media/usb rw - btrfs /dev/sdb1 rw")
    elif reason in {"LVM2_member", "zfs_member", "linux_raid_member", "ddf_raid_member", "bcache"}:
        host.add_part(fstype=reason)
    elif reason == "hidden_member":  # lsblk shows one signature, the partition has two
        host.add_part(fstype="ext4", signature="zfs_member")
    elif reason == "whole_disk_member":
        host.fstype_of_disk = "LVM2_member"
    elif reason == "swap":
        host.add_part(fstype="swap")
    elif reason == "active_swap":
        host.add_part()
        host.write("proc/swaps", "Filename Type Size Used Priority\n/dev/sdb1 partition 1 0 -2\n")
    elif reason == "holder":
        host.add_part(fstype="crypto_LUKS")
        host.write("sys/class/block/sdb1/holders/dm-5/x", "")
        host.write("sys/class/block/dm-5/dm/name", "somebody")
    elif reason == "fstab":
        host.add_part(fstype="ext4", uuid="0000-1111")
        host.write("etc/fstab", "# comment\nUUID=0000-1111 /mnt/archive ext4 defaults 0 2\n")
    elif reason == "mount_unit":
        host.add_part(fstype="ext4", uuid="0000-1111")
        host.write("etc/systemd/system/mnt-pve-archive.mount", "[Mount]\nWhat=/dev/disk/by-uuid/0000-1111\n")
    elif reason == "open":
        host.users = [{"pid": 4242, "name": "kvm"}]
    elif reason == "read_only":
        host.read_only = True
    elif reason == "guests_unknown":
        (host.root / "etc/pve/lxc").rmdir()


PART = {"fstype": "ext4", "uuid": "0a1b-2C3D", "label": "My Backup", "partlabel": "data"}
LINKS = {"/dev/disk/by-id/usb-WD_1058-part1": "/dev/sdb1", "/dev/disk/by-path/pci-usb-0:3-part1": "/dev/sdb1", "/dev/disk/by-id/ata-SYS-part1": "/dev/sda1"}


@pytest.mark.parametrize(
    ("source", "named"),
    [
        ("UUID=0a1b-2c3d", True),
        ('UUID="0a1b-2C3D"', True),
        ("PARTUUID=99999999-9999-4999-8999-999999999999", True),
        ("LABEL=My\\040Backup", True),
        ("PARTLABEL=data", True),
        ("/dev/sdb1", True),
        ("/dev/sdb", True),
        ("/dev/disk/by-id/usb-WD_1058-part1", True),
        ("/dev/disk/by-path/pci-usb-0:3-part1", True),
        ("/dev/disk/by-label/My\\x20Backup", True),
        ("/dev/disk/by-uuid/0a1b-2C3D", True),
        # Whole values: parts, longer names, another case, another disk.
        ("UUID=0a1b", False),
        ("LABEL=My", False),
        ("LABEL=data", False),
        ("PARTLABEL=data2", False),
        ("PARTLABEL=DATA", False),
        ("/dev/sdb10", False),
        ("/dev/disk/by-id/ata-SYS-part1", False),
        ("/dev/disk/by-label/data", False),
        ("nas:/data", False),
        ("tmpfs", False),
    ],
)
def test_a_disk_declared_on_the_host_is_recognised_by_every_name(host, disks, monkeypatch, source, named):
    host.add_part(**PART)
    monkeypatch.setattr(direct_disk.os.path, "realpath", lambda path, **_: LINKS.get(str(path), str(path)))

    def codes():
        return [item["code"] for item in disks.state(SERIAL, describe=True)["refusals"]]

    assert "configured_mount" not in codes()
    # The other fields hold values of the disk: only the first one counts.
    host.write("etc/fstab", f"# {source} /old ext4\n{source} /srv/data ext4 defaults,comment=/dev/sdb1 0 2\n")
    assert ("configured_mount" in codes()) is named
    host.write("etc/fstab", "")
    plain = source.replace("\\040", " ")
    host.write("etc/systemd/system/srv-data.mount", f"[Unit]\nDescription=data /dev/sdb1\n[Mount]\nWhat={plain}\nWhere=/srv/data\n")
    assert ("configured_mount" in codes()) is named


@pytest.mark.parametrize(
    ("reason", "code"),
    [
        ("not_usb", "not_usb"),
        ("system_disk", "system_disk"),
        ("boot_partition", "system_disk"),
        ("mounted", "mounted"),
        ("mounted_btrfs", "mounted"),
        ("LVM2_member", "storage_member"),
        ("zfs_member", "storage_member"),
        ("linux_raid_member", "storage_member"),
        ("ddf_raid_member", "storage_member"),
        ("bcache", "storage_member"),
        ("hidden_member", "storage_member"),
        ("whole_disk_member", "storage_member"),
        ("swap", "swap"),
        ("active_swap", "swap"),
        ("holder", "in_use"),
        ("fstab", "configured_mount"),
        ("mount_unit", "configured_mount"),
        ("open", "in_use"),
        ("read_only", "read_only"),
        ("guests_unknown", "guests_unknown"),
    ],
)
def test_refused_whatever_the_request_says(host, disks, reason, code):
    give_reason(host, reason)
    state = disks.state(SERIAL, describe=True)
    assert code in [item["code"] for item in state["refusals"]]
    assert state["content"] is None  # no content_id: there is nothing to confirm
    assert refused(disks, host).error_code == code
    # Not even with the confirmation of the exact content.
    exact = disks.content(disks.find(SERIAL))["content_id"]
    assert refused(disks, host, erase=exact).error_code == code


@pytest.mark.parametrize(
    ("path", "text", "vmid"),
    [
        ("qemu-server/100.conf", "usb0: host=2-3,usb3=1\n", "100"),
        ("qemu-server/100.conf", "usb0: host=1058:25a3\n", "100"),
        ("qemu-server/100.conf", "usb1: host=0x1058:0x25A3\n", "100"),
        ("qemu-server/101.conf", "scsi1: /dev/sdb,size=2T\n", "101"),
        ("qemu-server/101.conf", "name: x\n\n[PENDING]\nusb0: host=2-3\n", "101"),
        ("qemu-server/102.conf", "usb0: mapping=backup-disk\n", "102"),
        ("lxc/200.conf", "mp0: /dev/sdb,mp=/data\n", "200"),
        ("lxc/200.conf", "dev0: /dev/sdb,mode=0660\n", "200"),
        ("lxc/201.conf", "lxc.mount.entry: /dev/sdb dev/sdb none bind,create=file\n", "201"),
        ("lxc/201.conf", "lxc.cgroup2.devices.allow: b 8:16 rwm\n", "201"),
    ],
)
def test_refused_when_a_vm_or_a_container_has_the_disk(host, disks, path, text, vmid):
    host.write("etc/pve/mapping/usb.cfg", "usb: backup-disk\n\tmap node=pve,id=1058:25a3,path=2-3\n")
    host.write(f"etc/pve/{path}", text)
    error = refused(disks, host)
    assert error.error_code == "passed_to_guest"
    assert [guest["vmid"] for guest in error.params["guests"]] == [vmid]


@pytest.mark.parametrize(
    "text",
    [
        "usb0: host=2-4\n",
        "usb0: spice\n",
        "usb0: mapping=zigbee\n",
        "description: /dev/sdb was here\n",
        "#usb0: host=2-3\n",
        "name: x\n\n[before-upgrade]\nusb0: host=2-3\n",
        "scsi0: local-lvm:vm-100-disk-0,size=32G\n",
    ],
)
def test_another_device_in_a_vm_is_no_reason_to_refuse(host, disks, text):
    host.write("etc/pve/mapping/usb.cfg", "usb: zigbee\n\tmap node=pve,id=10c4:ea60\n")
    host.write("etc/pve/qemu-server/100.conf", text)
    assert disks.state(SERIAL, describe=True)["refusals"] == []


def test_refused_without_a_serial_number(host, disks):
    for serial in ("", "  ", "00000000", "ab"):
        with pytest.raises(DirectDiskError) as caught:
            disks.prepare(serial, CLEAR)
        assert caught.value.error_code == "serial_missing"
    # A disk without a serial: udev falls back on the model, shared by every such disk.
    host.udev["sdb"] = {"ID_SERIAL": "Generic_External_Disk"}
    for shown in ("", "Generic_External_Disk"):  # what lsblk prints, by version
        host.serials["sdb"] = shown
        with pytest.raises(DirectDiskError) as caught:
            disks.prepare("Generic_External_Disk", CLEAR)
        assert caught.value.error_code == "serial_missing"
    assert_nothing_written(host)


def test_refused_when_two_disks_have_the_same_serial(host, disks):
    host.serials["sdc"] = "wx12a-3456789"
    host.plug_usb("sdc", port="4")
    error = refused(disks, host)
    assert error.error_code == "serial_ambiguous"
    assert error.params["devices"] == ["/dev/sdb", "/dev/sdc"]


def test_a_device_name_is_not_an_identity(host, disks):
    for name in ("/dev/sdb", "sdb1"):
        with pytest.raises(DirectDiskError) as caught:
            disks.prepare(name, CLEAR)
        assert caught.value.error_code == "disk_absent"
    assert_nothing_written(host)


def test_the_disk_swapped_during_the_preparation_is_not_written(host, disks):
    """Same serial, other device: caught by the check made right before each write."""

    def swap(argv):
        if argv[:2] == ["wipefs", "--all"]:
            host.write("sys/block/sdb/diskseq", "8")

    host.on_command = swap
    result = operation(disks.prepare(SERIAL, CLEAR))
    assert (result["status"], result["error_code"]) == ("failed", "disk_changed")
    assert not ran(host, "sfdisk") and not ran(host, "mkfs.ext4")


# --- a disk with data ---------------------------------------------------------------


def test_data_is_refused_with_its_description_then_erased_on_the_right_confirmation(host, disks):
    host.add_part(fstype="ntfs", label="PHOTOS", uuid="AA")
    error = refused(disks, host)
    assert error.error_code == "disk_has_data"
    content = error.params["content"]
    assert [(item["kind"], item["type"], item["label"]) for item in content["items"]] == [("partition", "ntfs", "PHOTOS")]
    assert refused(disks, host, erase="0" * 64).error_code == "content_changed"

    # The content changed since the operator looked at it.
    host.add_part(fstype="ext4", uuid="BB")
    assert refused(disks, host, erase=content["content_id"]).error_code == "content_changed"

    now = disks.state(SERIAL, describe=True)["content"]["content_id"]
    result = operation(disks.prepare(SERIAL, ENCRYPTED, key=KEY, erase=now))
    assert result["status"] == "done"
    assert host.inner_fs == FS_UUID


def test_a_disk_without_any_signature_may_still_hold_data(host, disks):
    host.blank = False
    error = refused(disks, host)
    assert error.error_code == "disk_has_data"
    assert error.params["content"]["items"][0]["kind"] == "unknown"


def test_an_old_pbs_datastore_is_named(host, disks, monkeypatch):
    host.add_part(fstype="ext4", uuid="AA")
    monkeypatch.setattr(disks, "_which", lambda tool: f"/usr/sbin/{tool}")
    listings = {
        "ls -p /": "/2/040755/0/0/./4096/\n/11/040755/0/0/lost+found/16384/\n/12/040755/34/34/rotation-a/4096/\n",
        "ls -p /rotation-a": "/12/040755/34/34/./4096/\n/13/040750/34/34/.chunks/4096/\n",
    }
    host.cmd_debugfs = lambda argv, _text: (0, listings.get(argv[argv.index("-R") + 1], ""))
    content = disks.state(SERIAL, describe=True)["content"]
    assert content["pbs_datastore"] is True
    assert [item["kind"] for item in content["items"]] == ["pbs_datastore"]


def test_a_disk_prepared_by_another_pbo_is_named(host, disks):
    host.add_part(fstype="crypto_LUKS", partlabel="pbo-somethingelse", uuid="AA")
    assert [item["kind"] for item in disks.state(SERIAL, describe=True)["content"]["items"]] == ["pbo_disk"]


# --- preparation and resume -----------------------------------------------------------


def test_preparation_encrypted(host, disks):
    result = prepared(disks)
    assert result["result"] == {"recovery_set": True}
    assert host.keys == {0: KEY, 1: RECOVERY}
    assert host.opened is None  # left locked: mounting is another operation
    command = ran(host, "cryptsetup", "luksFormat")[0]
    assert command[command.index("--type") + 1] == "luks2"


def test_preparation_without_encryption(host, disks):
    prepared(disks, CLEAR)
    assert (host.parts[0]["fstype"], host.parts[0]["uuid"]) == ("ext4", FS_UUID)
    assert not ran(host, "cryptsetup")


def test_a_finished_preparation_sent_again_writes_nothing(host, disks):
    prepared(disks)
    host.commands.clear()
    prepared(disks)
    assert not [argv for argv in host.commands if argv[0] in {"sfdisk", "mkfs.ext4"} or {"--all", "luksFormat", "luksAddKey"} & set(argv)]


STOPS = [
    ["sfdisk"],
    ["cryptsetup", "luksFormat"],
    ["cryptsetup", "luksAddKey"],
    ["cryptsetup", "open", "--type"],
    ["mkfs.ext4"],
]


@pytest.mark.parametrize("stop", STOPS, ids=" ".join)
@pytest.mark.parametrize("reboot", [False, True], ids=["agent restarted", "host restarted"])
def test_preparation_goes_on_where_it_stopped(host, disks, stop, reboot):
    """The agent dies on each command in turn; the same request finishes the job."""

    class Killed(BaseException):
        pass

    def kill(argv):
        if argv[: len(stop)] == stop:
            raise Killed

    host.on_command = kill
    with pytest.raises(Killed):
        disks.prepare(SERIAL, ENCRYPTED, key=KEY, recovery_key=RECOVERY)
    if reboot:
        host.reboot()

    host.on_command = None
    host.commands.clear()
    again = FakeDisks(host)  # a new agent process
    assert again.state(SERIAL, ENCRYPTED)["operation"]["status"] == "interrupted"
    result = operation(again.prepare(SERIAL, ENCRYPTED, key=KEY, recovery_key=RECOVERY))
    assert (result["status"], result["result"]) == ("done", {"recovery_set": True})
    assert host.keys == {0: KEY, 1: RECOVERY} and host.inner_fs == FS_UUID
    if stop != ["sfdisk"]:  # the partition was there: nothing before it is done again
        assert not ran(host, "sfdisk") and not ran(host, "wipefs", "--all")


def test_an_interrupted_header_without_any_key_is_written_again(host, disks):
    host.add_part(partuuid=PARTUUID, partlabel="pbo-x", fstype="crypto_LUKS", uuid=LUKS_UUID)
    prepared(disks)
    assert host.keys[0] == KEY


def test_an_encrypted_volume_the_key_does_not_open_is_never_formatted(host, disks):
    host.add_part(partuuid=PARTUUID, partlabel="pbo-x", fstype="crypto_LUKS", uuid=LUKS_UUID)
    host.keys = {0: "another key"}
    result = operation(disks.prepare(SERIAL, ENCRYPTED, key=KEY))
    assert (result["status"], result["error_code"]) == ("failed", "key_rejected")
    assert not ran(host, "cryptsetup", "luksFormat") and not ran(host, "mkfs.ext4")


def test_a_prepared_partition_formatted_elsewhere_is_data_again(host, disks):
    host.add_part(partuuid=PARTUUID, partlabel="pbo-x", fstype="exfat", uuid="AA")
    assert refused(disks, host).error_code == "disk_has_data"


def test_a_failed_command_gives_a_code(host, disks):
    host.fail["mkfs.ext4"] = (1, "mkfs.ext4: device is bad")
    result = operation(disks.prepare(SERIAL, CLEAR))
    assert (result["status"], result["error_code"]) == ("failed", "format_failed")
    assert "device is bad" in result["message"]


def test_missing_cryptsetup_is_said_before_any_write(host, disks):
    host.missing.add("cryptsetup")
    error = refused(disks, host)
    assert error.error_code == "tool_missing"
    assert error.params == {"tool": "cryptsetup", "package": "cryptsetup"}
    assert "apt-get install cryptsetup" in str(error)
    assert disks.state(SERIAL)["cryptsetup"] is False
    prepared(disks, CLEAR)  # not needed without encryption


# --- mount ------------------------------------------------------------------------


def test_mount_is_done_by_pid_1_and_checked_in_the_host(host, disks):
    mounted(disks)
    # Never `mount`: it would stay inside the private namespace of the service.
    assert not ran(host, "mount") and not ran(host, "umount")
    assert "--options=nodev,nosuid,noexec" in ran(host, "systemd-mount")[0]
    assert ran(host, "chattr", "+i")
    state = disks.state(SERIAL, ENCRYPTED)
    assert state["mounted"] and state["unlocked"] and state["volume_found"]
    assert (host.root / "proc/1/root" / MOUNT_PATH.lstrip("/") / "dump").is_dir()


def test_a_mount_the_host_does_not_see_is_a_failure(host, disks):
    """What a plain `mount` would do under PrivateTmp: success, and nothing in /proc/1/mountinfo."""
    prepared(disks, CLEAR)
    host.cmd_systemd_mount = lambda _argv, _text: (0, "")
    result = operation(disks.mount(SERIAL, CLEAR))
    assert (result["status"], result["error_code"]) == ("failed", "mount_not_visible")


def test_mount_options_are_checked(host, disks):
    prepared(disks, CLEAR)

    def without_noexec(argv, _text):
        host.add_mount(f"90 25 8:17 / {argv[-1]} rw,nosuid,nodev - ext4 {argv[-2]} rw")
        return 0, ""

    host.cmd_systemd_mount = without_noexec
    result = operation(disks.mount(SERIAL, CLEAR))
    assert (result["error_code"], result["params"]) == ("mount_options", {"missing": ["noexec"]})


def test_mounting_twice_changes_nothing(host, disks):
    mounted(disks)
    host.commands.clear()
    assert operation(disks.mount(SERIAL, ENCRYPTED, key=KEY))["status"] == "done"
    assert not ran(host, "systemd-mount") and not ran(host, "cryptsetup", "open")


def test_mount_after_a_restart_between_unlock_and_mount(host, disks):
    prepared(disks)
    host.open()
    assert operation(disks.mount(SERIAL, ENCRYPTED, key=KEY))["status"] == "done"
    assert len(host.layers()) == 1


def units(host, journal="", **states):
    """What systemd answers about a failed mount: unit name -> its properties."""

    def show(argv, _input):
        blocks = []
        for name in argv[argv.index("--") + 1 :]:
            known = states.get(name, {"LoadState": "not-found", "ActiveState": "inactive", "Result": "success"})
            blocks.append("\n".join(f"{key}={value}" for key, value in {"Id": name, **known}.items()))
        return 0, "\n\n".join(blocks) + "\n"

    host.cmd_systemctl_show = show
    host.cmd_journalctl = lambda _argv, _input: (0, journal)
    host.fail["systemd-mount"] = (1, f"A dependency job for {UNIT} failed.")


UNIT = f"mnt-pbo-{disk_key(SERIAL)}.mount"
LOADED = {"LoadState": "loaded", "ActiveState": "inactive", "Result": "success"}


def test_a_failed_mount_names_the_unit_to_blame_two_levels_up(host, disks):
    """/mnt on a filesystem of its own, waiting for a service that fails."""
    prepared(disks, CLEAR)
    units(host, "cloud-init.service: Failed with result 'exit-code'.", **{
        "mnt.mount": {**LOADED, "Requires": 'system.slice cloud-init.service'},
        "cloud-init.service": {**LOADED, "ActiveState": "failed", "Result": "exit-code", "Requires": "sysinit.target"},
    })  # fmt: skip
    failed = operation(disks.mount(SERIAL, CLEAR))
    assert failed["error_code"] == "mount_dependency_failed" and failed["params"]["units"] == ["cloud-init.service"]
    detail = failed["params"]["detail"]
    assert "cloud-init.service: ActiveState=failed Result=exit-code" in detail and f"{UNIT}: ActiveState=" in detail
    assert "Failed with result 'exit-code'" in detail and f"A dependency job for {UNIT} failed." in detail
    assert not [argv for argv in ran(host, "systemctl", "show") if "sysinit.target" in argv or "system.slice" in argv]
    command = ran(host, "systemd-mount")[0]
    assert "--quiet" not in command and "--collect" not in command  # both would hide the reason
    assert ran(host, "systemctl", "reset-failed")[-1][-1] == UNIT


def test_a_device_that_never_comes_is_named(host, disks):
    """The device has no state that says it failed: only the journal does."""
    prepared(disks, CLEAR)
    device = r"dev-disk-cloud-azure_resource\x2dpart1.device"
    journal = f"Job {device}/start failed with result 'timeout'.\nJob mnt.mount/start failed with result 'dependency'."
    units(host, journal, **{"mnt.mount": {**LOADED, "BindsTo": '"' + device.replace("\\", "\\\\") + '"'}, device: LOADED})
    failed = operation(disks.mount(SERIAL, CLEAR))
    assert failed["params"]["units"] == [device] and f"{device}: ActiveState=inactive Result=timeout" in failed["params"]["detail"]


@pytest.mark.parametrize("unit", ["mnt.mount", "systemd-fsck@dev-sdb1.service"])
def test_a_failing_neighbour_is_named(host, disks, unit):
    prepared(disks, CLEAR)
    units(host, **{unit: {**LOADED, "ActiveState": "failed", "Result": "exit-code"}})
    assert operation(disks.mount(SERIAL, CLEAR))["params"]["units"] == [unit]


def test_a_mount_that_fails_by_itself_blames_nobody(host, disks):
    prepared(disks, CLEAR)
    units(host, "mount: wrong fs type\n" * 100, **{UNIT: {**LOADED, "ActiveState": "failed", "Result": "exit-code"}})
    failed = operation(disks.mount(SERIAL, CLEAR))
    assert failed["error_code"] == "mount_failed" and "units" not in failed["params"]
    assert "Result=exit-code" in failed["params"]["detail"] and "wrong fs type" in failed["params"]["detail"]
    assert len(failed["params"]["detail"]) <= direct_disk.MAX_DETAIL


def test_the_detail_is_bounded_holds_no_key_and_is_never_the_cause_of_another_error(host, disks):
    prepared(disks)
    units(host, f"oops {KEY}\n" + "x" * 9000)
    failed = operation(disks.mount(SERIAL, ENCRYPTED, key=KEY))
    assert KEY not in str(failed) and "oops ***" in failed["params"]["detail"]
    assert len(failed["params"]["detail"]) <= direct_disk.MAX_DETAIL
    host.missing.add("journalctl")
    assert operation(disks.mount(SERIAL, ENCRYPTED, key=KEY))["error_code"] == "mount_failed"


def test_files_in_the_mount_point_stop_the_mount(host, disks):
    prepared(disks, CLEAR)
    host.write(f"proc/1/root{MOUNT_PATH}/forgotten.txt", "x")
    assert operation(disks.mount(SERIAL, CLEAR))["error_code"] == "mountpoint_not_empty"
    assert not host.layers()


@pytest.mark.skipif(os.name == "nt", reason="symbolic links need a privilege on Windows")
def test_a_symbolic_link_is_not_a_mount_point(host, disks):
    prepared(disks, CLEAR)
    (host.root / "proc/1/root/mnt/pbo").mkdir()
    (host.root / "elsewhere").mkdir()
    (host.root / "proc/1/root" / MOUNT_PATH.lstrip("/")).symlink_to(host.root / "elsewhere")
    assert operation(disks.mount(SERIAL, CLEAR))["error_code"] == "mountpoint_unsafe"
    assert not host.layers()


def test_another_disk_or_another_filesystem_is_not_mounted(host, disks):
    prepared(disks, CLEAR)
    other = Volume("44444444-4444-4444-8444-444444444444", FS_UUID)
    assert operation(disks.mount(SERIAL, other))["error_code"] == "volume_missing"
    host.parts[0]["uuid"] = "55555555-5555-4555-8555-555555555555"
    assert operation(disks.mount(SERIAL, CLEAR))["error_code"] == "filesystem_mismatch"


def test_a_disk_mounted_elsewhere_is_not_mounted_twice(host, disks):
    prepared(disks, CLEAR)
    host.add_mount("90 25 8:17 / /media/usb rw - ext4 /dev/sdb1 rw")
    assert operation(disks.mount(SERIAL, CLEAR))["error_code"] == "mounted"


def test_a_disk_passed_to_a_vm_since_then_is_not_mounted(host, disks):
    prepared(disks, CLEAR)
    host.write("etc/pve/qemu-server/100.conf", "usb0: host=2-3\n")
    assert operation(disks.mount(SERIAL, CLEAR))["error_code"] == "passed_to_guest"


def test_a_wrong_key_is_named(host, disks):
    prepared(disks)
    host.keys = {0: "x"}
    assert operation(disks.mount(SERIAL, ENCRYPTED, key=KEY))["error_code"] == "key_rejected"


# --- unmount ----------------------------------------------------------------------


def test_unmount_syncs_unmounts_locks_and_spins_down(host, disks):
    mounted(disks)
    host.commands.clear()
    result = operation(disks.unmount(SERIAL, spin_down=True))
    assert (result["status"], result["result"]) == ("done", {"pulled": False})
    order = [" ".join(argv[:2]) for argv in host.commands if argv[0] in {"sync", "systemctl", "cryptsetup"}]
    assert order == ["sync -f", "systemctl stop", "cryptsetup close"]
    assert host.spun == ["/dev/sdb"]
    state = disks.state(SERIAL, ENCRYPTED)
    assert not state["mounted"] and not state["unlocked"]
    # Again: nothing left to do, no error.
    assert operation(disks.unmount(SERIAL))["status"] == "done"


def test_a_busy_disk_says_who_uses_it_and_is_never_forced(host, disks):
    mounted(disks)
    host.commands.clear()
    host.users = [{"pid": 4242, "name": "vzdump"}]
    result = operation(disks.unmount(SERIAL))
    assert (result["status"], result["error_code"]) == ("failed", "disk_in_use")
    assert result["params"]["users"] == [{"pid": 4242, "name": "vzdump"}]
    assert "vzdump (4242)" in result["message"]
    assert len(host.layers()) == 1 and host.opened
    assert not ran(host, "systemd-run") and not ran(host, "umount") and not ran(host, "cryptsetup")


def test_a_unit_that_refuses_to_stop_is_not_forced_either(host, disks):
    mounted(disks)
    host.commands.clear()
    host.fail["systemctl stop"] = (1, "target is busy")
    result = operation(disks.unmount(SERIAL))
    assert result["error_code"] == "unmount_failed"
    assert len(host.layers()) == 1
    assert not ran(host, "systemd-run") and not ran(host, "cryptsetup")


def test_a_loop_device_or_a_mount_below_keeps_the_disk_busy(host, disks):
    mounted(disks, CLEAR)
    host.write("sys/block/loop3/loop/backing_file", f"{MOUNT_PATH}/dump/image.raw")
    host.add_mount(f"91 90 7:3 / {MOUNT_PATH}/dump/x rw - ext4 /dev/loop3 rw")
    users = operation(disks.unmount(SERIAL))["params"]["users"]
    assert [user["name"] for user in users] == ["loop3", f"{MOUNT_PATH}/dump/x"]


def test_unmount_resumes_when_only_the_lock_was_left(host, disks):
    prepared(disks)
    host.open()
    assert operation(disks.unmount(SERIAL))["status"] == "done"
    assert host.opened is None


# --- a disk pulled out ------------------------------------------------------------


@pytest.mark.parametrize("volume", [ENCRYPTED, CLEAR], ids=["encrypted", "clear"])
@pytest.mark.parametrize("plugged_back", [False, True])
def test_a_pulled_disk_is_detached_lazily_then_locked(host, disks, volume, plugged_back):
    mounted(disks, volume)
    host.pull()
    if plugged_back:
        host.plug_back()
    state = disks.state(SERIAL, volume)
    assert state["dead"] and not state["mounted"] and not state["unlocked"]
    host.commands.clear()
    result = operation(disks.unmount(SERIAL, spin_down=True))
    assert (result["status"], result["result"]) == ("done", {"pulled": True})
    assert ran(host, "systemd-run")[0][-3:] == ["umount", "--lazy", MOUNT_PATH]
    assert not host.layers() and host.opened is None and host.spun == []
    assert disks.state(SERIAL, volume)["dead"] is False


def test_mounting_a_disk_that_came_back_cleans_first(host, disks):
    mounted(disks, CLEAR)
    host.pull()
    host.plug_back()
    assert operation(disks.mount(SERIAL, CLEAR))["status"] == "done"
    assert len(host.layers()) == 1 and " 8:33 " in host.layers()[0]


def test_a_pulled_disk_still_held_by_a_program_is_released_later(host, disks):
    mounted(disks)
    host.pull()
    host.fail["cryptsetup close"] = (5, "Device is still in use.")
    assert operation(disks.unmount(SERIAL))["status"] == "done"
    assert ran(host, "dmsetup", "remove", "--deferred")
    # The disk is back but the program still runs: said, never mounted on top.
    host.plug_back()
    assert operation(disks.mount(SERIAL, ENCRYPTED, key=KEY))["error_code"] == "stale_volume_in_use"
    host.fail.clear()
    assert operation(disks.mount(SERIAL, ENCRYPTED, key=KEY))["status"] == "done"


# --- one operation at a time ----------------------------------------------------------


def test_one_operation_at_a_time_per_disk(host):
    disks = FakeDisks(host, background=True)
    entered, release = threading.Event(), threading.Event()

    def hold(argv):
        if argv[0] == "sfdisk":
            entered.set()
            release.wait(5)

    host.on_command = hold
    disks.prepare(SERIAL, CLEAR)
    assert entered.wait(5)
    running = disks.state(SERIAL)["operation"]
    assert (running["status"], running["step"]) == ("running", "partition")
    for start in (lambda: disks.mount(SERIAL, CLEAR), lambda: disks.unmount(SERIAL)):
        with pytest.raises(DirectDiskError) as caught:
            start()
        assert caught.value.error_code == "disk_busy"
    release.set()
    for _ in range(200):
        if disks.operation(disk_key(SERIAL))["status"] != "running":
            break
        threading.Event().wait(0.02)
    assert disks.operation(disk_key(SERIAL))["status"] == "done"


# --- the keys -----------------------------------------------------------------------


def test_recovery_key_replaced_only_once_the_new_one_works(host, disks):
    prepared(disks)
    host.fail["cryptsetup luksAddKey"] = (1, "no space")
    result = operation(disks.replace_recovery_key(SERIAL, ENCRYPTED, key=KEY, recovery_key=OTHER_RECOVERY))
    assert result["error_code"] == "recovery_key_failed"
    assert host.keys == {0: KEY, 1: RECOVERY}
    host.fail.clear()
    result = operation(disks.replace_recovery_key(SERIAL, ENCRYPTED, key=KEY, recovery_key=OTHER_RECOVERY))
    assert result["status"] == "done"
    assert host.keys == {0: KEY, 2: OTHER_RECOVERY}


def test_recovery_key_replacement_resumes_between_add_and_remove(host, disks):
    prepared(disks)
    host.keys[2] = OTHER_RECOVERY
    disks.replace_recovery_key(SERIAL, ENCRYPTED, key=KEY, recovery_key=OTHER_RECOVERY)
    assert host.keys == {0: KEY, 2: OTHER_RECOVERY}


def test_the_keys_only_reach_the_standard_input(host, monkeypatch, caplog):
    """Looks for both keys everywhere the agent could leave them, through the
    HTTP routes, in the normal case and in every failure."""
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(direct_disk, "disks", FakeDisks(host))
    monkeypatch.setitem(
        server.app.dependency_overrides, server.get_settings, lambda: server.AgentSettings(server_token="t" * 32, role="host")
    )
    client = TestClient(server.app, raise_server_exceptions=False)
    volume = {"partuuid": PARTUUID, "fs_uuid": FS_UUID, "luks_uuid": LUKS_UUID}
    body = {"serial": SERIAL, "volume": volume, "key": KEY, "recovery_key": RECOVERY}
    answers = []

    def post(route, payload):
        response = client.post(f"/direct-disk/{route}", json=payload, headers={"X-Agent-Token": "t" * 32})
        answers.append(response.text)
        return response.status_code

    def everything():
        for route in ("prepare", "mount", "recovery-key"):
            assert post(route, body) in (200, 409)
        assert post("state", {"serial": SERIAL, "volume": volume, "describe": True}) == 200
        assert post("unmount", {"serial": SERIAL}) == 200

    everything()
    # cryptsetup repeating the key in its error…
    for command in ("open", "luksFormat", "luksAddKey", "luksKillSlot", "luksDump"):
        host.fail = {f"cryptsetup {command}": (1, "bad key {stdin}")}
        everything()
    host.fail = {}

    # …a timeout (the exception holds the input), a bug, a refused body.
    def timeout(argv):
        if argv[0] == "cryptsetup":
            raise subprocess.TimeoutExpired(argv, 1, output=KEY, stderr=RECOVERY)

    def bug(argv):
        if argv[0] == "cryptsetup":
            raise ValueError(f"{KEY} {RECOVERY}")

    for host.on_command in (timeout, bug, None):
        everything()
    for wrong in ({**body, "volume": {}}, {**body, "serial": ""}, {**body, "key": KEY * 9}, {"key": KEY, "recovery_key": RECOVERY}):
        assert post("prepare", wrong) == 422
        assert post("recovery-key", wrong) == 422

    assert any(KEY in text for text in host.inputs) and any(RECOVERY in text for text in host.inputs)
    stored = "".join(path.read_text(encoding="utf-8", errors="replace") for path in host.root.rglob("*") if path.is_file())
    records = "".join(f"{record.getMessage()} {record.exc_info} {record.exc_text}" for record in caplog.records)
    for secret in (KEY, RECOVERY):
        for place in ("".join(answers), stored, json.dumps(host.commands), caplog.text, records):
            assert secret not in place


# --- the disk report ------------------------------------------------------------------


def report_node(serial, mapping, path):
    child = {"name": mapping, "kname": "dm-3", "type": "crypt", "mountpoint": path, "fstype": "ext4"}
    part = {"name": "sdb1", "kname": "sdb1", "type": "part", "fstype": "crypto_LUKS", "mountpoint": None, "children": [child]}
    return {"name": "sdb", "kname": "sdb", "type": "disk", "serial": serial, "children": [part]}


def test_an_unlocked_disk_stays_in_the_disk_report():
    key = disk_key(SERIAL)
    assert get_exclusion_reason(report_node(SERIAL, f"pbo-{key}", MOUNT_PATH), {}) is None
    # Anybody else's mapping still excludes the disk, whatever its name.
    assert get_exclusion_reason(report_node("OTHER12345", f"pbo-{key}", None), {}) == "backs virtual or mapped storage"
    assert get_exclusion_reason(report_node(SERIAL, "pve-root", None), {}) == "backs virtual or mapped storage"
    assert not is_own_mapping({"type": "lvm", "name": f"pbo-{key}"}, SERIAL)


def test_an_identifier_holding_pve_does_not_hide_the_disk():
    serial = "PVE00012345"
    key = disk_key(serial)
    assert "pve" in key
    node = report_node(serial, f"pbo-{key}", f"/mnt/pbo/{key}")
    node["children"][0]["mountpoint"] = f"/mnt/pbo/{key}"  # not encrypted
    assert get_exclusion_reason(node, {}) is None


def test_the_tools_this_host_lacks_are_named_with_their_package():
    """Phase 8.6: the last check of the setup wizard."""
    assert direct_disk.missing_tools(lambda tool: f"/usr/sbin/{tool}") == []
    lacking = direct_disk.missing_tools(lambda tool: None if tool == "cryptsetup" else tool)
    assert lacking == [{"tool": "cryptsetup", "package": "cryptsetup"}]


@pytest.mark.parametrize(("role", "expected"), [("host", [{"tool": "x", "package": "y"}]), ("pbs", [])])
def test_the_version_tells_the_missing_tools(monkeypatch, role, expected):
    monkeypatch.setattr(server, "missing_tools", lambda: [{"tool": "x", "package": "y"}])
    settings = server.AgentSettings(**{**server.get_settings().__dict__, "role": role})
    assert server.version(None, settings)["missing_tools"] == expected
