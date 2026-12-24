"""A Proxmox host in memory: one USB disk, and the commands of agent/direct_disk.py
acting on it (lsblk, wipefs, sfdisk, blkid, cryptsetup, mkfs.ext4, systemd…).

/proc, /sys and /etc are real folders under a temporary directory, so the code
that reads them runs for real."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from agent.direct_disk import DirectDisks, Paths, Volume, disk_key

SERIAL = "WX12A3456789"
PARTUUID = "11111111-1111-4111-8111-111111111111"
FS_UUID = "22222222-2222-4222-8222-222222222222"
LUKS_UUID = "33333333-3333-4333-8333-333333333333"
KEY = "a1" * 32
RECOVERY = "ABCDE-FGHJK-MNPQR-STVWX-YZ012-34567-89ABC-DEFGH"
OTHER_RECOVERY = "ZZZZZ-FGHJK-MNPQR-STVWX-YZ012-34567-89ABC-DEFGH"
CLEAR = Volume(PARTUUID, FS_UUID)
ENCRYPTED = Volume(PARTUUID, FS_UUID, LUKS_UUID)
ROOT_MOUNT = "25 1 8:1 / / rw,relatime - ext4 /dev/sda1 rw\n"


class Host:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.commands: list[list[str]] = []
        self.inputs: list[str] = []
        self.missing: set[str] = set()
        self.fail: dict[str, tuple[int, str]] = {}  # command -> (exit code, stderr; {stdin} = what it was given)
        self.on_command = None  # called with the arguments before a command runs
        self.present = True
        self.blank = True
        self.read_only = False
        self.gone: set[str] = set()
        self.serials = {"sdb": SERIAL}
        self.udev: dict[str, dict[str, str]] = {}
        self.parts: list[dict] = []
        self.fstype_of_disk: str | None = None
        self.keys: dict[int, str] = {}
        self.inner_fs: str | None = None  # filesystem UUID inside the encrypted volume
        self.opened: str | None = None
        self.spun: list[str] = []
        self.users: list[dict] = []
        self.folder_devno: str | None = None  # another device under dump/ than the mounted one
        for folder in ("proc/1/root/mnt", "sys/class/block", "sys/block", "etc/pve/qemu-server", "etc/pve/lxc"):
            (root / folder).mkdir(parents=True, exist_ok=True)
        self.write("proc/1/mountinfo", ROOT_MOUNT)
        self.write("sys/block/sdb/diskseq", "7")
        self.plug_usb("sdb")

    # --- files ---

    def write(self, path: str, text: str) -> None:
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def plug_usb(self, name: str, port: str = "3") -> None:
        for key, value in {"busnum": "2", "devpath": port, "idVendor": "1058", "idProduct": "25a3"}.items():
            self.write(f"sys/block/{name}/device/{key}", value)

    def unplug_usb(self, name: str) -> None:
        shutil.rmtree(self.root / f"sys/block/{name}/device")

    def add_mount(self, line: str) -> None:
        path = self.root / "proc/1/mountinfo"
        path.write_text(path.read_text(encoding="utf-8") + line + "\n", encoding="utf-8")

    def add_part(self, **values) -> dict:
        part = {"partuuid": "99999999-9999-4999-8999-999999999999", "fstype": None, "uuid": None, "label": None, "partlabel": None, **values}
        self.parts.append(part)
        return part

    # --- state changes ---

    def open(self, name: str = f"pbo-{disk_key(SERIAL)}") -> None:
        self.opened = name
        self.write("sys/class/block/dm-0/dm/name", name)
        self.write("sys/class/block/dm-0/dev", "253:0")
        self.write("sys/class/block/dm-0/slaves/sdb1/dev", "8:17")
        self.write("sys/class/block/sdb1/holders/dm-0/x", "")

    def close(self) -> None:
        self.opened = None
        shutil.rmtree(self.root / "sys/class/block/dm-0", ignore_errors=True)
        shutil.rmtree(self.root / "sys/class/block/sdb1/holders", ignore_errors=True)

    def pull(self) -> None:
        """The disk is pulled out: its devices go, mounts and mappings stay."""
        self.present = False
        self.gone |= {"8:16", "8:17"}
        shutil.rmtree(self.root / "sys/class/block/dm-0/slaves", ignore_errors=True)
        shutil.rmtree(self.root / "sys/class/block/sdb1", ignore_errors=True)

    def plug_back(self) -> None:
        """The same disk, under the numbers the kernel gives to a new device."""
        self.present = True
        self.base = 32
        self.write("sys/block/sdb/diskseq", "9")

    base = 16

    def reboot(self) -> None:
        self.close()
        self.write("proc/1/mountinfo", ROOT_MOUNT)

    def layers(self) -> list[str]:
        return [line for line in (self.root / "proc/1/mountinfo").read_text(encoding="utf-8").splitlines() if " /mnt/pbo/" in line]

    # --- commands ---

    def run(self, argv, *, input="", **_kwargs):  # noqa: A002 - same name as subprocess.run
        self.commands.append(list(argv))
        self.inputs.append(input)
        if self.on_command:
            self.on_command(argv)
        if argv[0] in self.missing:
            raise FileNotFoundError(argv[0])
        name = " ".join(argv[:2]) if argv[0] in {"cryptsetup", "systemctl"} else argv[0]
        if name in self.fail:
            code, stderr = self.fail[name]
            return subprocess.CompletedProcess(argv, code, "", stderr.replace("{stdin}", input))
        handler = getattr(self, "cmd_" + name.replace(" ", "_").replace("-", "_").replace(".", "_"), None)
        code, out = handler(argv, input) if handler else (0, "")
        return subprocess.CompletedProcess(argv, code, out, "")

    def cmd_lsblk(self, _argv, _input):
        system = {"name": "sda", "kname": "sda", "path": "/dev/sda", "type": "disk", "size": 10**12, "serial": "SYSTEM01", "maj:min": "8:0"}
        disks = [system]
        for index, (name, serial) in enumerate(self.serials.items()):
            if name == "sdb" and not self.present:
                continue
            node = {"name": name, "kname": name, "path": f"/dev/{name}", "type": "disk", "size": 2 * 10**12, "serial": serial}
            node |= {"ro": self.read_only, "maj:min": f"8:{self.base + 64 * index}", "children": []}
            if name == "sdb":
                node["fstype"] = self.fstype_of_disk
                for number, part in enumerate(self.parts, start=1):
                    self.write(f"sys/class/block/sdb{number}/partition", str(number))
                    child = {"name": f"sdb{number}", "kname": f"sdb{number}", "path": f"/dev/sdb{number}", "type": "part", "size": 10**12}
                    node["children"].append({**child, "maj:min": f"8:{self.base + number}", **{k: v for k, v in part.items() if k != "signature"}})
            disks.append(node)
        return 0, json.dumps({"blockdevices": disks})

    def cmd_wipefs(self, argv, _input):
        device = argv[-1]
        part = None if device == "/dev/sdb" else self.parts[int(device[-1]) - 1]
        if "--all" in argv:
            if part is None:
                self.parts, self.fstype_of_disk, self.blank = [], None, True
            else:
                part.update(fstype=None, uuid=None)
            return 0, ""
        found = []
        if part is None:
            kinds = (["gpt"] if self.parts else []) + ([self.fstype_of_disk] if self.fstype_of_disk else [])
        else:
            kinds = [kind for kind in (part.get("fstype"), part.get("signature")) if kind]
        for kind in kinds:
            found.append({"device": device[5:], "offset": "0x438", "type": kind, "uuid": (part or {}).get("uuid")})
        return 0, json.dumps({"signatures": found}) if found else ""

    def cmd_sfdisk(self, _argv, text):
        values = dict(item.strip().split("=", 1) for item in text.splitlines()[1].split(","))
        self.parts = []
        self.add_part(partuuid=values["uuid"], partlabel=values["name"])
        self.keys, self.inner_fs = {}, None
        return 0, ""

    def cmd_blkid(self, argv, _input):
        device = argv[-1]
        if "/mapper/" in device:
            kind, uuid = ("ext4", self.inner_fs) if self.inner_fs else (None, None)
        else:
            part = self.parts[int(device[-1]) - 1]
            kind, uuid = part.get("fstype"), part.get("uuid")
        return (0, f"UUID={uuid}\nTYPE={kind}\n") if kind else (2, "")

    def cmd_mkfs_ext4(self, argv, _input):
        uuid = argv[argv.index("-U") + 1]
        if "/mapper/" in argv[-1]:
            self.inner_fs = uuid
        else:
            self.parts[0].update(fstype="ext4", uuid=uuid)
        return 0, ""

    def cmd_cryptsetup_luksFormat(self, argv, text):
        self.parts[0].update(fstype="crypto_LUKS", uuid=argv[argv.index("--uuid") + 1])
        self.keys = {int(argv[argv.index("--key-slot") + 1]): text}
        self.inner_fs = None
        return 0, ""

    def cmd_cryptsetup_open(self, argv, text):
        slots = [int(argv[argv.index("--key-slot") + 1])] if "--key-slot" in argv else list(self.keys)
        if text not in [self.keys.get(slot) for slot in slots]:
            return 2, ""
        if "--test-passphrase" not in argv:
            self.open(argv[-1])
        return 0, ""

    def cmd_cryptsetup_luksDump(self, _argv, _input):
        return 0, json.dumps({"keyslots": {str(slot): {} for slot in self.keys}})

    def cmd_cryptsetup_luksAddKey(self, argv, text):
        old, new = text.splitlines()
        if old not in self.keys.values():
            return 2, ""
        self.keys[int(argv[argv.index("--key-slot") + 1])] = new
        return 0, ""

    def cmd_cryptsetup_luksKillSlot(self, argv, _input):
        del self.keys[int(argv[-1])]
        return 0, ""

    def cmd_cryptsetup_close(self, _argv, _input):
        if self.layers():
            return 5, ""
        self.close()
        return 0, ""

    def cmd_dmsetup(self, _argv, _input):
        return 0, ""  # deferred: gone once the last file is closed

    def cmd_systemd_mount(self, argv, _input):
        devno = "253:0" if "/mapper/" in argv[-2] else f"8:{self.base + 1}"
        options = next(arg for arg in argv if arg.startswith("--options=")).partition("=")[2]
        self.add_mount(f"90 25 {devno} / {argv[-1]} rw,{options},relatime - ext4 {argv[-2]} rw")
        return 0, ""

    def _drop_layer(self) -> None:
        lines = (self.root / "proc/1/mountinfo").read_text(encoding="utf-8").splitlines()
        last = max(index for index, line in enumerate(lines) if " /mnt/pbo/" in line)
        folder = self.root / "proc/1/root" / lines[last].split()[4].lstrip("/")
        shutil.rmtree(folder / "dump", ignore_errors=True)  # it was on the disk
        self.write("proc/1/mountinfo", "\n".join(lines[:last] + lines[last + 1 :]) + "\n")

    def cmd_systemctl_stop(self, _argv, _input):
        self._drop_layer()
        return 0, ""

    def cmd_systemd_run(self, argv, _input):
        assert argv[-3:-1] == ["umount", "--lazy"]
        self._drop_layer()
        return 0, ""


class FakeDisks(DirectDisks):
    """Only what needs real devices is replaced."""

    def __init__(self, host: Host, *, background: bool = False) -> None:
        self.host = host
        etc = host.root / "etc"
        super().__init__(
            paths=Paths(proc=host.root / "proc", sys=host.root / "sys", dev=Path("/dev"), pve=etc / "pve", etc=etc, state=host.root / "state"),
            run=host.run,
            which=lambda tool: None if tool in host.missing or tool == "debugfs" else f"/usr/sbin/{tool}",
            spin_down=lambda path: host.spun.append(path) or {},
            sleep=lambda _seconds: None,
            background=background,
        )

    def _udev(self, name):
        return self.host.udev.get(name, {})

    def _blank(self, disk):
        return self.host.blank

    def _gone(self, devno):  # /sys/dev/block/8:17 is not a legal name on every system
        return not devno or devno in self.host.gone

    def _processes_on(self, matches):
        return list(self.host.users)

    def _devno_of(self, _descriptor):
        return self.host.folder_devno or self._layers(disk_key(SERIAL))[0]["devno"]
