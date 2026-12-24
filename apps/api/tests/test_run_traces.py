"""Phase 8.2: moving the PBS code behind an engine changed nothing. Each run
type is played against the fake PBS and compared with the trace recorded BEFORE
the move (fixtures/run_traces.json): journal lines and PBS calls, interleaved in
the order they happened, then the final state of the run and of the disk.

A deliberate change of behaviour records them again: PBO_RECORD_TRACES=1."""

import json
import os
import re
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import pytest
from pbs_fake import FakePBS, fake_settings
from test_disk_guards import T0, _disk, _flow, _run, _source

from app.models import ExternalBackupRun, ExternalDisk
from app.services import run_control
from app.services.disk_handoff import DiskHandoffError
from app.services.external_backups import execute_external_backup_run

TRACES = Path(__file__).parent / "fixtures" / "run_traces.json"
TIMESTAMP = re.compile(r"^\[[^]]+\] ")
RUN_STATE = (
    "current_step", "message", "progress_message", "return_code", "command_summary", "execution_cwd", "target_path",
    "pbs_sync_job_id", "pbs_remote_id", "failed_groups", "interrupted",
)
DISK_STATE = (
    "handoff_status", "pbs_handoff_slot", "pbs_visible", "connected", "pbs_datastore_name", "pbs_mount_path",
    "prepared_as_pbs_datastore", "verify_required", "verify_recommended", "damaged_snapshots",
)


class Recorder:
    """Journal lines and PBS calls of one run, in order."""

    def __init__(self, fake: FakePBS, session_factory, run_id: int) -> None:
        self.fake, self.session_factory, self.run_id = fake, session_factory, run_id
        self.trace: list[str] = []
        self.seen = {"stdout_log": 0, "stderr_log": 0}
        original = fake._route

        def route(method, path, body, params):
            self.journal()
            if method != "GET":
                self.trace.append(f"PBS {method} {path}")
            return original(method, path, body, params)

        fake._route = route

    def journal(self) -> None:
        with self.session_factory() as db:
            run = db.get(ExternalBackupRun, self.run_id)
            for stream in self.seen:
                lines = (getattr(run, stream) or "").splitlines()
                self.trace += [f"{stream[:6]} {TIMESTAMP.sub('', line)}" for line in lines[self.seen[stream]:]]
                self.seen[stream] = len(lines)


def _cancel_at(fake: FakePBS, worker: str, run_id: int) -> None:
    original = fake._task

    def task(kind, *args, **kwargs):
        upid = original(kind, *args, **kwargs)
        if kind == worker:
            fake.tasks[upid]["hang"] = True
            run_control.request(run_id)
        return upid

    fake._task = task


def _fail_at(fake: FakePBS, worker: str) -> None:
    original = fake._task
    fake._task = lambda kind, *args, **kwargs: original(kind, *args, **({**kwargs, "exitstatus": "read error"} if kind == worker else kwargs))


def _handoff_error(*_args, **_kwargs):
    raise DiskHandoffError("disk_not_plugged", "The disk is not plugged in.", technical="lsusb: nothing")


SCENARIOS = {
    "first_backup": {},
    "backup_verified_and_ejected": {"second": True, "run": {"verify_after_backup": True, "auto_eject_after_success": True}},
    "backup_verification_required_first": {"second": True, "disk": {"verify_required": True}},
    "backup_sync_fails": {"second": True, "fail": "syncjob"},
    "backup_cleanup_fails": {"second": True, "fail": "prune"},
    "backup_verify_fails": {"run": {"verify_after_backup": True, "auto_eject_after_success": True}, "corrupt": True},
    "backup_agent_mode": {"mode": "agent", "run": {"verify_after_backup": True, "group_filter": ["group:vm/100"]}},
    "handoff_fails": {"handoff": _handoff_error},
    "verification": {"second": True, "run": {"verify_only": True, "verify_after_backup": True}},
    "verification_ejects": {"second": True, "run": {"verify_only": True, "verify_after_backup": True, "auto_eject_after_success": True}},
    "verification_fails": {"second": True, "corrupt": True, "run": {"verify_only": True, "verify_after_backup": True}},
    "repair": {"second": True, "damaged": True, "run": {"repair": True}},
    "cancelled_during_copy": {"second": True, "cancel": "syncjob", "run": {"auto_eject_after_success": True}},
    "cancelled_during_verification": {"second": True, "cancel": "verify", "run": {"verify_only": True, "verify_after_backup": True}},
    "cancelled_before_start": {"cancel": "now"},
}


def _play(name: str, db, session_factory) -> dict:
    scenario = SCENARIOS[name]
    fake = FakePBS()
    _source(fake)
    disk = _disk(db)
    key = f"vm/100/{T0}"
    with ExitStack() as stack:
        _flow(stack, fake, session_factory)
        stack.enter_context(patch("app.services.disk_eject._detach_usb_passthrough_from_pbs_vm", lambda disk: "detached"))
        stack.enter_context(patch("app.services.disk_eject._attempt_disk_spin_down", lambda disk: "Disk spin-down/power-off attempted."))
        if scenario.get("second"):
            execute_external_backup_run(_run(db, disk).id)
            db.expire_all()
            disk = db.get(ExternalDisk, disk.id)
            disk.pbs_visible, disk.pbs_handoff_slot = True, "usb0"
        for field, value in scenario.get("disk", {}).items():
            setattr(disk, field, value)
        if scenario.get("corrupt"):
            fake.corrupt = {key}
        if scenario.get("damaged"):
            disk.damaged_snapshots = [{"key": key, "group": "vm/100", "time": "x", "in_source": True}]
        db.commit()
        if scenario.get("mode"):
            agent = fake_settings(pbs_mode=scenario["mode"])
            for module in ("external_backups", "post_sync"):
                stack.enter_context(patch(f"app.services.{module}.get_settings", lambda: agent))
        if scenario.get("handoff"):
            stack.enter_context(patch("app.services.external_backups.handoff_disk_to_pbs", scenario["handoff"]))
        run = _run(db, disk, **scenario.get("run", {}))
        if scenario.get("cancel") == "now":
            run_control.request(run.id)
        elif scenario.get("cancel"):
            _cancel_at(fake, scenario["cancel"], run.id)
        if scenario.get("fail"):
            _fail_at(fake, scenario["fail"])
        recorder = Recorder(fake, session_factory, run.id)
        execute_external_backup_run(run.id)
        recorder.journal()
    db.expire_all()
    run, disk = db.get(ExternalBackupRun, run.id), db.get(ExternalDisk, disk.id)
    return {
        "trace": recorder.trace,
        "run": {"status": run.status.value, **{field: getattr(run, field) for field in RUN_STATE}},
        "disk": {field: getattr(disk, field) for field in DISK_STATE},
    }


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_a_run_does_exactly_what_it_did_before_the_engines(name, db, session_factory):
    played = json.loads(json.dumps(_play(name, db, session_factory)))
    recorded = json.loads(TRACES.read_text(encoding="utf-8")) if TRACES.exists() else {}
    if os.getenv("PBO_RECORD_TRACES"):
        recorded[name] = played
        TRACES.write_text(json.dumps(recorded, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    assert played == recorded[name]
