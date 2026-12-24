"""vzdump as Proxmox runs it, for test_direct_backup.py: a task advances by one
frame each time PBO reads its status, writes its log and its files on the disk of
the simulated host (test_direct_mode.py)."""

import time
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx

GIB = 1024**3
SECRET = "name-of-the-machine"


class Tasks:
    """`plan[guest]` changes the normal course: "fail" | "full" | "locked" |
    "empty" | "silent" | "warnings" | "timeout"."""

    def __init__(self, host) -> None:
        self.host, self.pve = host, host.pve
        self.plan: dict[str, str] = {}
        self.at: dict[tuple[str, int], object] = {}  # (guest, frame) -> what happens then
        self.wait_for_lock: set[str] = set()
        self.size = {"100": 4 * GIB, "101": 2 * GIB, "102": GIB}
        self.seen: list[dict] = []
        self.refuse: Exception | None = None
        self.lose_answer = False
        self.clock = int(time.time()) - 1000
        self.pve.launch, self.pve.advance = self.launch, self.advance

    def launch(self, data):
        self.seen.append(data)
        if self.refuse is not None:
            raise self.refuse
        upid = self.start(str(data["vmid"]), data["storage"])
        if self.lose_answer:
            self.lose_answer = False
            raise httpx.ReadTimeout("no answer")
        return upid

    def start(self, vmid, storage, user="pbo@pve!pbo"):
        # The clock of the tasks follows the real one: PBO compares both.
        self.clock = max(self.clock + 2, int(time.time()))
        kind = "qemu" if f"qemu/{vmid}" in self.pve.guests else "lxc"
        upid = f"UPID:pve1:{len(self.pve.tasks) + 4096:08X}:0000ABCD:{self.clock:08X}:vzdump:{vmid}:{user}:"
        local = datetime.fromtimestamp(self.clock, ZoneInfo(self.pve.zone))
        self.pve.tasks[upid] = {
            "vmid": vmid, "kind": kind, "storage": storage, "status": "running", "exitstatus": None, "frame": 0, "log": [],
            "stem": f"vzdump-{kind}-{vmid}-{local:%Y_%m_%d-%H_%M_%S}",
            "started": f"{local:%Y-%m-%d %H:%M:%S}",
        }  # fmt: skip
        return upid

    def advance(self, task):
        if task["status"] == "stopped":
            return
        files, log, vmid = self.host.files, task["log"], task["vmid"]
        is_vm = task["kind"] == "qemu"
        guest, ext = (f"vm/{vmid}", "vma") if is_vm else (f"ct/{vmid}", "tar")
        temporary, final = f"{task['stem']}.{ext}.dat", f"{task['stem']}.{ext}.zst"
        size, plan = self.size.get(vmid, GIB), self.plan.get(guest)
        if task.get("stop"):
            log.append("ERROR: interrupted by signal")
            self._end(task, "interrupted by signal")  # its files stay, as with a killed vzdump
            return
        frame = task["frame"]
        if action := self.at.pop((guest, frame), None):
            action()
        if frame == 0 and guest in self.wait_for_lock:
            self.wait_for_lock.discard(guest)
            log.append("INFO: trying to get global lock - waiting...")
            return
        task["frame"] += 1
        if frame == 0:
            if log:
                log.append("INFO: got global lock")
            if plan == "timeout":
                reason = "can't acquire lock '/var/run/vzdump.lock' - got timeout"
                log.append(f"ERROR: {reason}")
                return self._end(task, reason)
            log += [
                f"INFO: starting new backup job: vzdump {vmid} --storage {task['storage']} --mode snapshot --compress zstd",
                f"INFO: Starting Backup of VM {vmid} ({task['kind']})",
                f"INFO: Backup started at {task['started']}",
                "INFO: status = running",
                f"INFO: VM Name: {SECRET}",
            ]
            if plan == "locked":
                log.append(f"ERROR: Backup of VM {vmid} failed - VM is locked (backup)")
                self.pve.guests[f"{task['kind']}/{vmid}"]["lock"] = "backup"
                return self._end(task, "job errors")
        elif frame == 1:
            log.append(f"INFO: creating vzdump archive '/mnt/pbo/wd123abcd/dump/{final}'")
            files[temporary] = size // 4
        elif frame == 2:
            files[temporary] = size // 2
            if is_vm:
                log.append("INFO:  50% (1.0 GiB of 2.0 GiB) in 3s, read: 341.3 MiB/s, write: 200.0 MiB/s")
            if plan == "full":
                log += [
                    "INFO: zstd: error 70 : Write error : cannot write block : No space left on device",
                    "ERROR: vma_queue_write: write error - Broken pipe",
                    f"ERROR: Backup of VM {vmid} failed - vma_queue_write: write error - Broken pipe",
                ]
                return self._end(task, "job errors")
            if plan == "fail":
                log.append(f"ERROR: Backup of VM {vmid} failed - command 'tar' failed: exit code 2")
                return self._end(task, "job errors")
        else:
            files.pop(temporary, None)
            if plan != "silent":
                files[final] = 0 if plan == "empty" else size
            log += [f"INFO: Finished Backup of VM {vmid} (00:00:10)", "INFO: Backup job finished successfully", "TASK OK"]
            self._end(task, "WARNINGS: 1" if plan == "warnings" else "OK")
        return None

    def _end(self, task, exitstatus):
        task["status"], task["exitstatus"] = "stopped", exitstatus
        if exitstatus not in {"OK", "WARNINGS: 1"}:
            self.host.files[f"{task['stem']}.log"] = 1  # moved away with the backup when it succeeds
