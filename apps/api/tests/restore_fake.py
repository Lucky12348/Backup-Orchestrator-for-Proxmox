"""Restores as Proxmox runs them, for test_direct_restore.py: what each version of
the sources does, step by step (qemu-server PVE/QemuServer.pm
`restore_vma_archive`, pve-container PVE/API2/LXC.pm `create_vm`).

`release`: what a failed restore to a new number leaves. "9.2.15" (and 8.4.10):
qemu-server removes the lock and keeps the reservation. "9.2.16": it removes the
reservation, or keeps it locked when a volume is left. pve-container always
removes it; from 6.1.24 it keeps it locked when a volume is left."""

import re
import time
from datetime import datetime, timezone
from urllib.parse import parse_qs, unquote

import httpx

GIB = 1024**3
SLOT = re.compile(r"^(?:scsi|ide|sata|virtio|efidisk|rootfs|mp|unused)\d*$")


def volume(value: str) -> str:
    return str(value).split(",")[0]


class Restores:
    """`plan`: "fail" (after the data started) | "early" (before anything is
    destroyed) | "killed" (Proxmox could not tidy up) | "stuck" (it could not
    remove the volumes)."""

    release = "9.2.15"

    def __init__(self, host, vzd) -> None:
        self.host, self.pve, self.vzd = host, host.pve, vzd
        self.pve.restores = self
        self.vzdump_advance, self.pve.advance = self.pve.advance, self.advance
        self.running: set[str] = set()
        self.elsewhere: dict[str, dict] = {}  # machines of another node
        self.ha: set[str] = set()
        self.snapshots: dict[str, dict[str, dict]] = {}  # "qemu/100" -> name -> configuration
        self.privileges = {"VM.Allocate", "VM.Config.Disk", "SDN.Use", "Datastore.AllocateSpace", "Datastore.Allocate", "Sys.Modify"}
        self.stores = {
            "local-lvm": {"type": "lvmthin", "content": {"images", "rootdir"}, "avail": 900 * GIB, "total": 1000 * GIB, "active": 1},
            "tank": {"type": "zfspool", "content": {"images", "rootdir"}, "avail": 900 * GIB, "total": 1000 * GIB, "active": 1},
            "pbo-wd123abcd": {"type": "dir", "content": {"backup"}, "avail": GIB, "total": GIB, "active": 1},
        }
        self.pve.storages |= {name: {"storage": name, "type": item["type"]} for name, item in self.stores.items() if not name.startswith("pbo-")}
        self.volumes = {volume(value) for config in self.pve.guests.values() for key, value in config.items() if SLOT.match(key) and ":" in str(value)}
        self.archives: dict[str, str] = {}  # file -> configuration, else the one the machine had now
        self.saved = {name: dict(config) for name, config in self.pve.guests.items()}
        self.saved_of: dict[str, dict] = {}  # file -> the machine when it was copied, if known
        self.new_mac = "NEW"
        self.plan: str | None = None
        self.asked: list[tuple[str, dict]] = []
        self.deleted: list[str] = []
        self.freed: list[str] = []  # volumes removed one by one
        self.busy = 0  # the next deletions of a volume that fail
        self.at: dict[int, object] = {}
        self.pbs = None  # pbs_fake.FakePBS, behind the storages of type "pbs"
        self.hidden: set[str] = set()  # snapshots the user of that storage may not see
        self.unreadable: set[str] = set()  # encrypted with another key
        self.lose_answer = False
        self.refuse: Exception | None = None

    # --- requests -----------------------------------------------------------------------
    def request(self, method, path, data):
        path, _, query = path.partition("?")
        asked = {key: values[0] for key, values in parse_qs(query).items()}
        parts = [unquote(part) for part in path.split("/")]
        if path == "cluster/resources":
            return [[self._listed(name, config) for name, config in self.pve.guests.items()] + list(self.elsewhere.values())]
        if path == "cluster/nextid":
            used = {name.split("/")[1] for name in self.pve.guests} | set(self.elsewhere)
            if "vmid" in asked and asked["vmid"] in used:
                raise RuntimeError(f"HTTP 400: Parameter verification failed. vmid: guest ID {asked['vmid']} is already in use")
            return [asked.get("vmid") or next(str(n) for n in range(100, 10**6) if str(n) not in used)]
        if path == "access/permissions":
            return [{asked["path"]: {name: 1 for name in self.privileges}}]
        if parts[2:] == ["vzdump", "extractconfig"]:
            return [self._archive(asked["volume"].split(":backup/")[1])]
        if parts[:3] == ["nodes", "pve1", "storage"] and len(parts) == 3:
            return [[{"storage": name, "type": item["type"], "avail": item["avail"], "total": item["total"], "active": item["active"]} for name, item in self.stores.items() if asked["content"] in item["content"]]]
        if self.pbs is not None and parts[:3] == ["nodes", "pve1", "storage"] and asked.get("content") == "backup" and self.stores[parts[3]]["type"] == "pbs":
            return [self._pbs_content(parts[3])]
        if parts[:3] == ["nodes", "pve1", "storage"] and "vmid" in asked:
            return [[{"volid": name, "content": "images"} for name in sorted(self.volumes) if name.startswith(f"{parts[3]}:vm-{asked['vmid']}-")]]
        if method == "DELETE" and parts[2:3] == ["storage"] and parts[-1] in self.volumes:
            return [self._free(parts[-1])]
        if parts[2:3] in (["qemu"], ["lxc"]):
            return self._guest(method, parts[2], parts[3:], data)
        return None

    def _listed(self, name, config):
        kind, vmid = name.split("/")
        return {"vmid": int(vmid), "type": kind, "node": "pve1", "name": config.get("name") or config.get("hostname"), "status": "running" if name in self.running else "stopped"}

    def _guest(self, method, kind, rest, data):
        if method == "POST" and not rest:
            return [self.launch(kind, dict(data))]
        if method == "DELETE":
            return [self._destroy(f"{kind}/{rest[0]}")]
        name = f"{kind}/{rest[0]}" if rest else ""
        if rest[1:] == ["status", "current"]:
            config = self.pve.guests[name]
            return [{"status": "running" if name in self.running else "stopped", "ha": {"managed": int(name in self.ha)}, **({"lock": config["lock"]} if "lock" in config else {})}]
        if rest[1:] == ["snapshot"]:
            return [[*({"name": snapshot} for snapshot in self.snapshots.get(name, {})), {"name": "current"}]]
        if rest[1:2] == ["snapshot"]:
            return [self.snapshots[name][rest[2]]]
        return None

    def _pbs_content(self, storage):
        """PVE/Storage/PBSPlugin.pm `list_volumes`."""
        found = []
        for item in self.pbs.snapshots["main"]:
            at = datetime.fromtimestamp(item["backup-time"], tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            encrypted = {"encrypted": item["fingerprint"]} if item.get("fingerprint") else {}
            found.append({"volid": f"{storage}:backup/{item['backup-type']}/{item['backup-id']}/{at}", "content": "backup", "size": item.get("size", 1), **encrypted})
        return [item for item in found if item["volid"].split(":backup/")[1] not in self.hidden]

    def _archive(self, file):
        if file in self.unreadable:
            raise RuntimeError("HTTP 500: proxmox-backup-client failed: Error: missing key - manifest was created with another key")
        if file in self.archives:
            return self.archives[file]
        kind, vmid = file.split("-")[1:3] if "/" not in file else ({"vm": "qemu", "ct": "lxc"}[file[:2]], file.split("/")[1])
        config = self.saved_of[file] if file in self.saved_of else self.saved[f"{kind}/{vmid}"]
        lines = [f"{key}: {value}" for key, value in config.items()]
        if kind == "qemu":
            lines += [
                f"#qmdump#map:{key}:drive-{key}:{volume(value).split(':')[0]}:raw:"
                for key, value in config.items()
                if SLOT.match(key) and "media=cdrom" not in value and "backup=0" not in value and not key.startswith("unused")
            ]
        return "\n".join(["#a comment", *lines, "", "[before]", "scsi9: local-lvm:vm-1-disk-9,size=1G"])

    # --- tasks ------------------------------------------------------------------------------
    def launch(self, kind, data):
        self.asked.append((kind, data))
        if self.refuse is not None:
            raise self.refuse
        vmid, name = str(data["vmid"]), f"{kind}/{data['vmid']}"
        exists = name in self.pve.guests
        assert not exists or data.get("force") == 1, "Proxmox refuses a number in use"
        assert name not in self.running and "start" not in data
        self.vzd.clock = max(self.vzd.clock + 2, int(time.time()))
        kinds = {"qemu": "qmrestore", "lxc": "vzrestore"}
        upid = f"UPID:pve1:{len(self.pve.tasks) + 4096:08X}:0000ABCD:{self.vzd.clock:08X}:{kinds[kind]}:{vmid}:pbo@pve!pbo:"
        old = dict(self.pve.guests.get(name, {}))
        self.pve.guests[name] = {**old, "lock": "create"}
        self.pve.tasks[upid] = {
            "vmid": vmid, "kind": kinds[kind], "status": "running", "exitstatus": None, "frame": 0, "log": [],
            "name": name, "data": data, "old": old, "new": [], "destroyed": False,
            "saved": self._archive((data.get("archive") or data["ostemplate"]).split(":backup/")[1]),
        }  # fmt: skip
        if self.lose_answer:
            self.lose_answer = False
            raise httpx.ReadTimeout("no answer")
        return upid

    def advance(self, task):
        if task["kind"] not in {"qmrestore", "vzrestore"}:
            return self.vzdump_advance(task)
        if task["status"] == "stopped":
            return None
        if task.get("stop"):
            return self._fail(task, "interrupted by signal")
        frame = task["frame"]
        if action := self.at.pop(frame, None):
            action()
            if task.get("stop"):
                return self._fail(task, "interrupted by signal")
        task["frame"] += 1
        is_vm = task["kind"] == "qmrestore"
        if frame == 0:
            task["log"].append("restore vma archive: secret-command" if is_vm else "recovering backed-up configuration from 'x'")
            if self.plan == "early":
                return self._fail(task, "unable to read the header")
            if is_vm:
                self._destroy_old(task)
            self._allocate(task)
            if not is_vm:
                self._destroy_old(task)
        elif frame == 1:
            if is_vm:
                zeroes = ", zeroes = 0% (0 bytes)" if self.pbs is not None else ""
                task["log"].append(f"progress 50% (read {(1 if zeroes else 2) * GIB} bytes{zeroes}, duration 4 sec)")
            if self.plan in {"fail", "killed", "stuck"}:
                return self._fail(task, "command 'zstd' failed: exit code 1")
        else:
            self.pve.guests[task["name"]] = task["config"]
            task["log"].append("TASK OK")
            task["status"], task["exitstatus"] = "stopped", "OK"
        return None

    def _allocate(self, task):
        data, vmid, is_vm = task["data"], task["vmid"], task["kind"] == "qmrestore"
        lines = [line for line in task["saved"].split("[before]")[0].splitlines()]
        config = dict(line.split(": ", 1) for line in lines if ": " in line and not line.startswith("#"))
        maps = {line.split(":")[1]: line.split(":")[3] for line in lines if line.startswith("#qmdump#map:")}
        listed = {key: value for key, value in data.items() if SLOT.match(key)}
        result = {}
        for key, value in config.items():
            if key.startswith("unused") or key == "lxc" or key.startswith("lxc."):
                continue
            if not SLOT.match(key) or "media=cdrom" in value:
                result[key] = re.sub(r"(hwaddr=|virtio=)[^,]+", rf"\g<1>{self.new_mac}", value) if data.get("unique") and key.startswith("net") else value
                continue
            if is_vm and key not in maps:
                continue
            if volume(value).startswith("/"):
                assert listed, "restoring to a bind mount is only possible for root"
                continue
            storage = (listed[key].split(":")[0] if listed else data.get("storage")) or (maps[key] if is_vm else "local")
            assert storage in self.stores and not storage.startswith("pbo-")
            number = next(n for n in range(100) if f"{storage}:vm-{vmid}-disk-{n}" not in self.volumes)
            name = f"{storage}:vm-{vmid}-disk-{number}"
            self.volumes.add(name)
            task["new"].append(name)
            result[key] = ",".join([name, *value.split(",")[1:]])
        task["config"] = result

    def _destroy_old(self, task):
        if not task["old"]:
            if task["kind"] == "qmrestore":  # the temporary configuration
                locked = self.release != "9.2.15" or task["data"]["archive"].endswith("Z")  # always, from PBS
                self.pve.guests[task["name"]] = {"memory": "128", **({"lock": "create"} if locked else {})}
            return
        task["destroyed"] = True
        kept_slots = {line.split(":")[1] for line in task["saved"].splitlines() if line.startswith("#qmdump#map:")}
        config = {"memory": "128", "lock": "create"}
        for key, value in task["old"].items():
            if SLOT.match(key) and ":" in value:
                if task["kind"] == "vzrestore" or key in kept_slots:
                    self.volumes.discard(volume(value))
        self.pve.guests[task["name"]] = config

    def _fail(self, task, why):
        task["log"].append(f"TASK ERROR: {why}")
        task["status"], task["exitstatus"] = "stopped", why
        if self.plan == "killed":
            return
        left = self.plan == "stuck" and bool(task["new"])
        if not left:
            self.volumes -= set(task["new"])
        if not task["old"]:
            self._leave(task, left)
        elif task["old"] and not task["destroyed"]:
            self.pve.guests[task["name"]] = task["old"]
        elif task["old"] and task["kind"] == "qmrestore":
            self.pve.guests[task["name"]] = {"memory": "128"}
        else:
            del self.pve.guests[task["name"]]

    def _leave(self, task, left):
        name, is_vm, former = task["name"], task["kind"] == "qmrestore", self.release == "9.2.15"
        if is_vm and former:
            self.pve.guests[name] = {key: value for key, value in self.pve.guests[name].items() if key != "lock"}
        elif not (left and not former):
            del self.pve.guests[name]
        else:
            self.pve.guests[name]["lock"] = "create"

    def _free(self, name):
        """PVE/API2/Storage/Content.pm `delete`: a task; a volume in use stays."""
        busy = self.busy > 0
        self.busy -= busy
        if not busy:
            self.volumes.discard(name)
            self.freed.append(name)
        vmid = name.split("-")[-3]
        upid = f"UPID:pve1:{len(self.pve.tasks) + 4096:08X}:0000ABCD:{int(time.time()):08X}:imgdel:{vmid}@{name.split(':')[0]}:pbo@pve!pbo:"
        self.pve.tasks[upid] = {"vmid": vmid, "kind": "imgdel", "status": "stopped", "exitstatus": "lvremove failed" if busy else "OK", "frame": 0, "log": []}
        return upid

    def _destroy(self, name):
        config = self.pve.guests.pop(name)
        assert "lock" not in config and name not in self.running
        self.volumes -= {volume(value) for key, value in config.items() if SLOT.match(key)}
        self.deleted.append(name)
        upid = f"UPID:pve1:{len(self.pve.tasks) + 4096:08X}:0000ABCD:{int(time.time()):08X}:qmdestroy:{name.split('/')[1]}:pbo@pve!pbo:"
        self.pve.tasks[upid] = {"vmid": name.split("/")[1], "kind": "qmdestroy", "status": "stopped", "exitstatus": "OK", "frame": 0, "log": []}
        return upid
