import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import PurePosixPath
from threading import Lock
from typing import Literal

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models import BackupRunStatus, ExternalBackupMode, ExternalBackupRun, ExternalDisk
from app.services.disk_handoff import handoff_disk_to_pbs  # noqa: F401 — looked up here by engines/pbs.py
from app.services.engines import BackupEngine, BackupModeNotAvailable, RestoreRequest, RunContext, VerifyFailed, get_engine
from app.services.external_backup_agent import AgentCommandError
from app.services.external_backup_agent import get_external_backup_agent_bridge
from app.services.external_backup_execution import build_export_target_path
from app.services.external_backup_execution import get_external_backup_execution_service  # noqa: F401 — same
from app.services import notifications, run_control, update_gate
from app.services.run_log import is_progress_line
from app.services.pbs_progress import parse_pbs_progress_line, summarize_pbs_failure


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ExternalBackupPlan:
    target_path: str
    mode: ExternalBackupMode
    preserves_existing_data: bool
    source: str = ""  # datastore copied, set by the engine


def _expected_pbs_mount_path(serial_number: str) -> PurePosixPath:
    return PurePosixPath("/mnt/pbo") / serial_number


def build_external_backup_plan(disk: ExternalDisk) -> ExternalBackupPlan:
    base_path = PurePosixPath(disk.pbs_mount_path).parent if disk.pbs_mount_path else _expected_pbs_mount_path(disk.serial_number)
    settings = get_settings()

    if disk.dedicated_backup_disk or not settings.external_backup_legacy_coexistence_enabled:
        return ExternalBackupPlan(
            target_path=build_export_target_path(str(base_path), disk.serial_number, ExternalBackupMode.DEDICATED),
            mode=ExternalBackupMode.DEDICATED,
            preserves_existing_data=False,
        )

    if settings.external_backup_legacy_coexistence_enabled and disk.allow_existing_data:
        return ExternalBackupPlan(
            target_path=build_export_target_path(str(base_path), disk.serial_number, ExternalBackupMode.COEXISTENCE),
            mode=ExternalBackupMode.COEXISTENCE,
            preserves_existing_data=True,
        )

    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="Disk must be dedicated before an external backup can run.",
    )


def _get_disk_or_404(db: Session, disk_id: int) -> ExternalDisk:
    disk = db.get(ExternalDisk, disk_id)
    if disk is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Disk not found")
    return disk


def get_external_backup_preview(db: Session, disk_id: int) -> dict[str, str | bool | int | None]:
    disk = _get_disk_or_404(db, disk_id)
    plan = build_external_backup_plan(disk)
    settings = get_settings()
    estimated_needed_gb = disk.usable_capacity_gb or disk.capacity_gb
    loop_size_gb = settings.external_loop_datastore_size_gb if plan.mode == ExternalBackupMode.COEXISTENCE else None
    target_path, target_datastore = plan.target_path, None
    if settings.pbs_mode == "api":
        # B48: the disk's own removable datastore, mounted by PBS on
        # /mnt/datastore/<name> (not the agent-mode "…/pbs-datastore").
        from app.services.external_backup_execution import build_dedicated_datastore_name
        from app.services.pbs_guards import fit_datastore_name

        target_datastore = fit_datastore_name(disk.pbs_datastore_name or build_dedicated_datastore_name(disk.serial_number))
        target_path = f"/mnt/datastore/{target_datastore}"
    return {
        "target_path": target_path,
        "target_datastore": target_datastore,
        "mode": plan.mode.value,
        "preserves_existing_data": plan.preserves_existing_data,
        "loop_image_size_gb": loop_size_gb,
        "loop_image_size_warning": bool(loop_size_gb is not None and estimated_needed_gb and loop_size_gb < estimated_needed_gb),
    }


def list_external_backup_runs(db: Session) -> list[ExternalBackupRun]:
    return list(
        db.scalars(select(ExternalBackupRun).order_by(ExternalBackupRun.started_at.desc()))
    )


def get_external_backup_run(db: Session, run_id: int) -> ExternalBackupRun:
    run = db.get(ExternalBackupRun, run_id)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="External backup run not found")
    return run


def delete_external_backup_run(db: Session, run_id: int) -> None:
    run = get_external_backup_run(db, run_id)
    if run.status in {BackupRunStatus.PENDING, BackupRunStatus.RUNNING}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Pending or running external backup runs cannot be deleted.",
        )

    _detach_planned_runs(db, [run.id])
    db.delete(run)
    db.commit()


def cleanup_external_backup_runs(db: Session, keep_last: int = 10) -> int:
    keep_last = max(0, keep_last)
    runs = list_external_backup_runs(db)
    protected_ids = {
        run.id
        for run in runs[:keep_last]
    } | {
        run.id
        for run in runs
        if run.status in {BackupRunStatus.PENDING, BackupRunStatus.RUNNING}
    }
    deletable = [
        run
        for run in runs
        if run.status == BackupRunStatus.FAILED and run.id not in protected_ids
    ]

    _detach_planned_runs(db, [run.id for run in deletable])
    for run in deletable:
        db.delete(run)
    db.commit()
    return len(deletable)


def _detach_planned_runs(db: Session, run_ids: list[int]) -> None:
    """B29: `scheduled_backup_runs.backup_run_id` references the run. Keep the
    planning history, drop the link (PostgreSQL refused the DELETE: 500)."""
    if not run_ids:
        return
    from sqlalchemy import update

    from app.models import DirectCopy, GuestRestore, ScheduledBackupRun

    db.execute(update(ScheduledBackupRun).where(ScheduledBackupRun.backup_run_id.in_(run_ids)).values(backup_run_id=None))
    # Direct mode: what tells PBO's own files on a disk outlives the run.
    for table in (DirectCopy, GuestRestore):
        db.execute(update(table).where(table.run_id.in_(run_ids)).values(run_id=None))
    db.flush()


def cleanup_legacy_external_export_objects() -> dict[str, object]:
    result = get_external_backup_agent_bridge().cleanup_legacy_external_export_objects()
    return {
        "ok": result.ok,
        "message": result.message,
        "return_code": result.return_code,
    }


def inspect_external_export_objects() -> dict[str, object]:
    result = get_external_backup_agent_bridge().inspect_external_export_objects()
    return {
        "ok": result.ok,
        "message": result.message,
        "return_code": result.return_code,
        "payload": result.payload or {},
    }


def cleanup_external_export_objects() -> dict[str, object]:
    result = get_external_backup_agent_bridge().cleanup_external_export_objects()
    return {
        "ok": result.ok,
        "message": result.message,
        "return_code": result.return_code,
        "payload": result.payload or {},
    }


# Serializes the "no active run" check with run creation. Without this, two
# near-simultaneous POST /external-backups/run calls can both pass
# assert_no_active_external_backup() before either commits, creating two
# concurrent runs that then drive the same USB passthrough/PBS slot at once.
# A single uvicorn worker is used (see infra/docker/api.Dockerfile), so an
# in-process lock is sufficient and stays correct against both Postgres (prod)
# and the SQLite test database.
_external_backup_run_lock = Lock()

# B44: the only journal steps accepted once a run is interrupted.
INTERRUPTION_STEPS = frozenset({"disk_pulled"})


class RunInterrupted(RuntimeError):
    """The disk was pulled out during the run (`run.interrupted` is set)."""


def check_interrupted(db: Session, run: ExternalBackupRun) -> None:
    """Checkpoint between two steps: disk pulled out (B44) or run cancelled (B56)."""
    db.refresh(run, attribute_names=["interrupted", "status"])
    if run.interrupted:
        raise RunInterrupted(run.interrupted)
    if run_control.is_requested(run.id):
        raise run_control.RunCancelled()


def run_external_backup(
    db: Session,
    disk_id: int | None,
    confirmation: bool,
    datastore_name: str | None = None,
    auto_eject_after_success: bool = False,
    group_filter: list[str] | None = None,
    verify_after_backup: bool = False,
    smart_override: bool = False,
    verify_only: bool = False,
    repair: bool = False,
    confirm_lost: bool = False,
    restore: RestoreRequest | None = None,
    on_created: Callable[[ExternalBackupRun], None] | None = None,
) -> ExternalBackupRun:
    """`on_created`: what must be written with the run, in the same transaction.
    `disk_id` None: a restore of a mode that needs no disk (`restores_from_disk`)."""
    engine = get_engine()  # refused first when the backup mode is not available
    if not confirmation:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="External backup execution requires explicit confirmation.",
        )

    with _external_backup_run_lock:
        assert_no_active_external_backup(db)

        disk = None
        if restore is None or engine.restores_from_disk:
            disk = _get_disk_or_404(db, disk_id)
        # B25: what readiness refuses (ejected, unplugged, not approved,
        # rejected, another run) creates no run: 409 with the coded reasons.
        from app.services.backup_readiness import local_disk_reasons

        # A failing disk is one more reason to restore what it holds.
        reasons = [] if disk is None else local_disk_reasons(db, disk, smart_override=smart_override or restore is not None)
        checked: dict = {}
        if restore is not None:
            # A disk that cannot be used says it all: nothing is asked to Proxmox.
            checked = {"reasons": []} if reasons else engine.restore_checks(db, disk, restore)
            engine_reasons, estimate = checked["reasons"], None
        else:
            engine_reasons, estimate = engine.start_checks(
                db, disk, source=datastore_name, group_filter=group_filter, verify_only=verify_only, repair=repair, confirm_lost=confirm_lost
            )
        reasons.extend(engine_reasons)
        if reasons:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"message": reasons[0]["message"], "code": reasons[0]["code"], "reasons": reasons},
            )
        # B49: the disk must be there NOW (asked to the host agent), not only
        # in the last report: absent = no run (button and planning alike).
        from app.services.disk_presence import require_present

        if disk is not None:
            require_present(db, disk)

        plan = engine.plan(disk, datastore_name)
        now = datetime.utcnow()
        run = ExternalBackupRun(
            disk_id=disk.id if disk is not None else None,
            status=BackupRunStatus.PENDING,
            started_at=now,
            finished_at=None,
            target_path=plan.target_path,
            datastore_name=plan.source,
            message=None,
            stdout_log=None,
            stderr_log=None,
            command_summary=None,
            execution_cwd=None,
            return_code=None,
            current_step="starting",
            progress_message="External backup run queued.",
            last_log_at=now,
            warning_messages=[],
            failed_groups=[],
            auto_eject_after_success=auto_eject_after_success and disk is not None,
            group_filter=group_filter or None,
            verify_after_backup=verify_after_backup or verify_only,
            verify_only=verify_only or None,
            repair=repair or None,
            restore=True if restore is not None else None,
            mode=plan.mode,
            created_at=now,
        )
        # Again: the checks above took time, and may have ended the transaction.
        update_gate.assert_open(db)
        db.add(run)
        if restore is not None:
            db.flush()
            engine.record_restore(db, run, disk, restore, checked)
        if on_created is not None:
            db.flush()
            on_created(run)
        db.commit()
        db.refresh(run)

    # Each run type has its own first line (B: not "external backup" for a verification).
    created = {
        "repair": "Repair run created, starting shortly.",
        "verify": "Verification run created, starting shortly.",
        "restore": "Restore run created, starting shortly.",
    }.get("restore" if restore is not None else "repair" if repair else "verify" if verify_only else "", "External backup run created. Background execution will start shortly.")
    append_external_backup_run_log(db, run.id, step="starting", message=created)
    from app.services import disk_profile

    if smart_override and disk is not None and disk.smart_status == "danger":
        append_external_backup_run_log(
            db, run.id, step="starting",
            message="SMART reports this disk as failing: backup started anyway on explicit confirmation.",
            stream="stderr",
        )
    if verify_after_backup and not verify_only:
        append_external_backup_run_log(
            db, run.id, step="starting", message="Verification of the copy requested: it runs after the sync."
        )
    if disk is not None and disk_profile.is_usb2(disk):
        append_external_backup_run_log(
            db, run.id, step="starting",
            message=f"USB 2.0 link ({disk.usb_speed_mbps} Mbit/s): the copy will be about 10× slower.",
        )
    if estimate and not estimate.get("known") and estimate.get("machines"):
        # Direct mode, a machine never copied: the size of its disks, a maximum.
        append_external_backup_run_log(
            db, run.id, step="starting",
            message=(
                f"Space check: at most {estimate['needed_bytes'] / 1024**3:.1f} GiB to copy, "
                f"{estimate['free_bytes'] / 1024**3:.1f} GiB free."
            ),
        )
    if estimate and estimate.get("known"):
        append_external_backup_run_log(
            db, run.id, step="starting",
            message=(
                f"Space check: about {estimate['needed_bytes'] / 1024**3:.1f} GiB to copy, "
                f"{estimate['free_bytes'] / 1024**3:.1f} GiB free."
            ),
        )
    db.refresh(run)
    return run


def _verify_only_reasons(disk: ExternalDisk) -> list[dict[str, str]]:
    if get_settings().pbs_mode != "api":
        return [{"code": "verify_api_mode_only", "message": "A verify-only run needs PBS_MODE=api."}]
    if not (disk.prepared_as_pbs_datastore and disk.pbs_datastore_name):
        return [{"code": "verify_needs_datastore", "message": "This disk holds no PBO datastore to verify."}]
    return []


def execute_external_backup_run(run_id: int) -> None:
    with run_control.bound(run_id):
        try:
            _execute_external_backup_run(run_id)
        finally:
            run_control.clear(run_id)


def _execute_external_backup_run(run_id: int) -> None:
    with SessionLocal() as db:
        run = db.get(ExternalBackupRun, run_id)
        if run is None:
            return
        if run.status in {BackupRunStatus.SUCCESS, BackupRunStatus.FAILED}:
            return
        disk = db.get(ExternalDisk, run.disk_id) if run.disk_id is not None else None
        if disk is None and run.disk_id is not None:
            append_external_backup_run_log(
                db,
                run_id,
                step="failure",
                message="Disk no longer exists.",
                stream="stderr",
                line="Disk no longer exists.",
            )
            _finish_run(db, run, BackupRunStatus.FAILED, "Disk no longer exists.", return_code=None)
            notifications.run_finished(run, None)
            return

        try:
            engine = get_engine()
            ctx = engine.open_run(db, run, disk, lambda **kwargs: append_external_backup_run_log(db, run.id, **kwargs))
        except BackupModeNotAvailable as exc:
            append_external_backup_run_log(db, run_id, step="failure", message=exc.message, stream="stderr")
            _finish_run(db, run, BackupRunStatus.FAILED, exc.message, return_code=None)
            notifications.run_finished(run, disk)
            return

        # Only an engine that finds its work again asks for a run already started.
        resumed = run.status == BackupRunStatus.RUNNING
        run.status = BackupRunStatus.RUNNING
        run.current_step = "starting"
        run.progress_message = "Starting external backup execution."
        db.add(run)
        db.commit()
        db.refresh(run)
        starting = "Starting the restore." if run.restore else "Starting the repair." if run.repair else "Starting the verification." if run.verify_only else "Starting external backup execution."
        if resumed:
            starting = "PBO restarted: the run goes on where it stopped."
        append_external_backup_run_log(db, run.id, step="starting", message=starting)

        try:
            check_interrupted(db, run)
            engine.make_available(ctx)
            check_interrupted(db, run)

            if run.restore:
                run.message = engine.restore(ctx)
            elif run.repair:
                run.message = engine.repair(ctx)
            elif run.verify_only:
                run.message = engine.verify_disk(ctx)
            else:
                engine.prepare_and_copy(ctx)
                # B24: the run stays RUNNING until the optional eject (step 6) is
                # done, so the backup and its eject are one run and one modal.
                run.message = f"{ctx.available_message} {ctx.export.message}".strip()
                # The handoff message is already in the journal; the preparation
                # details (target paths...) become timestamped lines, the PBS task
                # lines were streamed live (B22: no raw block merged at the end).
                _journal_block(db, run, "prepare_datastore", ctx.prepare.stdout_log)
                _journal_block(db, run, "sync_job", ctx.export.stdout_log)
                run.stderr_log = _merge_logs(run.stderr_log, ctx.prepare.stderr_log, ctx.export.stderr_log)
                run.command_summary = _merge_logs(ctx.prepare.command_summary, ctx.export.command_summary)
                run.execution_cwd = _merge_logs(ctx.prepare.execution_cwd, ctx.export.execution_cwd)
                run.return_code = ctx.export.return_code
                _apply_progress_text(run, ctx.export.stdout_log)
                # Phase 5f: Cleanup (retention + GC), contents, Verification.
                check_interrupted(db, run)
                if ctx.store:
                    steps = [engine.refresh_contents, *([engine.verify_copied] if run.verify_after_backup else [])]
                    steps.insert(len(steps) if engine.cleanup_last else 0, engine.cleanup)
                    for step in steps:
                        check_interrupted(db, run)
                        step(ctx)
                elif run.verify_after_backup:
                    ctx.log(step="verify", message="Verification skipped: no new version was copied.")
            run.current_step = "success"
            run.progress_message = run.message
            run.last_log_at = datetime.utcnow()
            backup_message = run.message
            if not run.restore:  # a machine that is back in Proxmox is a success, whatever follows
                check_interrupted(db, run)
            if ctx.failure is None:
                append_external_backup_run_log(db, run.id, step="success", message=run.message)

            if run.auto_eject_after_success or run.verify_only or run.repair or run.restore:
                if run.auto_eject_after_success:
                    engine.eject_within_run(ctx)
                else:
                    engine.release(ctx)
                db.refresh(run)
                if disk is not None:
                    db.refresh(disk)
            if ctx.failure is not None:
                raise ctx.failure
            run.status = BackupRunStatus.SUCCESS
            run.finished_at = datetime.utcnow()
            run.message = backup_message
            run.progress_message = backup_message
        except AgentCommandError as exc:
            run.status = BackupRunStatus.FAILED
            run.finished_at = datetime.utcnow()
            run.message = str(exc)
            run.stdout_log = _merge_logs(
                run.stdout_log,
                ctx.prepare.stdout_log if ctx.prepare else None,
                exc.stdout_log,
            )
            run.stderr_log = _merge_logs(
                run.stderr_log,
                ctx.prepare.stderr_log if ctx.prepare else None,
                exc.stderr_log,
                str(exc),
            )
            run.command_summary = _merge_logs(
                ctx.prepare.command_summary if ctx.prepare else None,
                exc.command_summary,
            )
            run.execution_cwd = _merge_logs(
                ctx.prepare.execution_cwd if ctx.prepare else None,
                exc.execution_cwd,
            )
            run.return_code = exc.return_code
            _apply_progress_text(run, exc.stdout_log)
            _apply_progress_text(run, exc.stderr_log)
            summary = engine.failure_summary(run, str(exc))
            if summary:
                run.message = summary
                run.progress_message = summary
            run.current_step = "failure"
            run.progress_message = run.progress_message or str(exc)
            run.last_log_at = datetime.utcnow()
            append_external_backup_run_log(db, run.id, step="failure", message=str(exc), stream="stderr", line=str(exc))
        except HTTPException as exc:
            # A coded failure (e.g. usb_device_not_found) keeps its code as the
            # step, translated by the UI; the technical detail goes to the log.
            code = getattr(exc, "code", None)
            technical = getattr(exc, "technical", None)
            run.status = BackupRunStatus.FAILED
            run.finished_at = datetime.utcnow()
            run.message = str(exc.detail)
            run.return_code = None
            run.current_step = code or "failure"
            run.progress_message = str(exc.detail)
            run.last_log_at = datetime.utcnow()
            # One ERR line, coded (translated by the UI). A coded handoff error
            # already reported its useful technical detail as an info line.
            append_external_backup_run_log(
                db,
                run.id,
                step=code or "failure",
                message=str(exc.detail),
                stream="stderr",
                line=None if code else technical,
            )
        except RunInterrupted:
            pass  # status, step and message were set when the removal was detected
        except run_control.RunCancelled:
            pass  # finished below (_finish_cancelled), once no PBS task runs any more
        except VerifyFailed as exc:
            run.status = BackupRunStatus.FAILED
            run.finished_at = datetime.utcnow()
            run.message = str(exc)
            run.return_code = None
            run.current_step = "verify_failed"
            run.progress_message = str(exc)
            run.last_log_at = datetime.utcnow()
        except RuntimeError as exc:
            run.status = BackupRunStatus.FAILED
            run.finished_at = datetime.utcnow()
            run.message = str(exc)
            run.stdout_log = _merge_logs(
                run.stdout_log,
                ctx.prepare.stdout_log if ctx.prepare else None,
                ctx.export.stdout_log if ctx.export else None,
            )
            run.stderr_log = _merge_logs(
                run.stderr_log,
                ctx.prepare.stderr_log if ctx.prepare else None,
                ctx.export.stderr_log if ctx.export else None,
                str(exc),
            )
            run.command_summary = _merge_logs(
                ctx.prepare.command_summary if ctx.prepare else None,
                ctx.export.command_summary if ctx.export else None,
            )
            run.execution_cwd = _merge_logs(
                ctx.prepare.execution_cwd if ctx.prepare else None,
                ctx.export.execution_cwd if ctx.export else None,
            )
            run.return_code = ctx.export.return_code if ctx.export else ctx.prepare.return_code if ctx.prepare else None
            _apply_progress_text(run, ctx.export.stdout_log if ctx.export else None)
            _apply_progress_text(run, ctx.export.stderr_log if ctx.export else None)
            summary = engine.failure_summary(run, str(exc))
            if summary:
                run.message = summary
                run.progress_message = summary
            run.current_step = "failure"
            run.progress_message = run.progress_message or str(exc)
            run.last_log_at = datetime.utcnow()
            append_external_backup_run_log(db, run.id, step="failure", message=str(exc), stream="stderr", line=str(exc))
        except Exception as exc:
            run.status = BackupRunStatus.FAILED
            run.finished_at = datetime.utcnow()
            run.message = str(exc)
            run.stderr_log = _merge_logs(run.stderr_log, str(exc))
            run.return_code = None
            run.current_step = "failure"
            run.progress_message = str(exc)
            run.last_log_at = datetime.utcnow()
            append_external_backup_run_log(db, run.id, step="failure", message=str(exc), stream="stderr", line=str(exc))

        db.refresh(run, attribute_names=["interrupted"])
        if run.interrupted:
            db.refresh(run, attribute_names=["stdout_log", "stderr_log"])  # the journal as written, not a stale merge
            _apply_interruption(run)
        elif run_control.is_requested(run.id) and run.status != BackupRunStatus.SUCCESS:
            _finish_cancelled(engine, ctx)
        engine.end_run(ctx)
        db.add(run)
        db.commit()
        notifications.run_finished(run, disk)


INTERRUPTION_MESSAGES = {
    "during_sync": "Interrupted: the disk was pulled out during the copy. The copy is incomplete and not guaranteed: the next backup starts with a verification.",
    # B46: a copy is finished only once its datastore is unmounted.
    "after_sync": "Interrupted: the disk was pulled out before its datastore was unmounted. The copy is not guaranteed: a verification is required.",
    # Direct mode: no datastore, a copy is a file.
    "during_copy": "Interrupted: the disk was pulled out during the copy. The machine being copied is not saved; its unfinished file is removed the next time the disk is mounted.",
    "after_copy": "Interrupted: the disk was pulled out before it was ejected. The last copies are not guaranteed: verify the disk once it is plugged back in.",
    "during_verify": "Interrupted: the disk was pulled out during the verification. Nothing is concluded about the backup being read.",
    "during_restore": "Interrupted: the disk was pulled out during the restore. The backup on the disk is not modified.",
    "after_restore": "The disk was pulled out before it was ejected. The restored machine is complete.",
}


CANCELLED_MESSAGE = "Cancelled by the operator."


def _finish_cancelled(engine: BackupEngine, ctx: RunContext) -> None:
    """B56: the operator cancelled the run and its task is already stopped. The
    engine gives the disk back, then the run ends as cancelled."""
    db, run = ctx.db, ctx.run
    db.refresh(run)
    if ctx.disk is not None:
        db.refresh(ctx.disk)
    engine.release_cancelled(ctx)
    run.status = BackupRunStatus.FAILED
    run.current_step = run_control.CANCELLED_STEP
    run.message = CANCELLED_MESSAGE
    run.progress_message = CANCELLED_MESSAGE
    run.finished_at = datetime.utcnow()
    run.last_log_at = datetime.utcnow()
    db.add(run)
    db.commit()
    append_external_backup_run_log(db, run.id, step=run_control.CANCELLED_STEP, message=CANCELLED_MESSAGE)
    db.refresh(run)


def _apply_interruption(run: ExternalBackupRun) -> None:
    message = INTERRUPTION_MESSAGES.get(run.interrupted or "", INTERRUPTION_MESSAGES["during_sync"])
    run.status = BackupRunStatus.FAILED
    run.current_step = "disk_pulled"
    run.message = message
    run.progress_message = message
    run.finished_at = run.finished_at or datetime.utcnow()


def append_external_backup_run_log(
    db: Session,
    run_id: int,
    *,
    step: str | None,
    message: str | None,
    stream: Literal["stdout", "stderr"] = "stdout",
    line: str | None = None,
    command: str | None = None,
) -> ExternalBackupRun:
    run = get_external_backup_run(db, run_id)
    # Other sessions append to the same run (PBS API backend progress, agent
    # callbacks): reload the logs before appending, or this session's copy
    # (expire_on_commit=False) would overwrite their lines. Pending changes
    # of this session are flushed first so the refresh cannot drop them.
    db.refresh(run, attribute_names=["interrupted"])
    if run.interrupted and step not in INTERRUPTION_STEPS:
        # B44: the run stopped when the disk was pulled out: no normal step
        # after, and an error handler's stale copy of the logs is dropped.
        db.refresh(run, attribute_names=["stdout_log", "stderr_log"])
        return run
    db.flush()
    db.refresh(run, attribute_names=["stdout_log", "stderr_log"])
    now = datetime.utcnow()
    clean_step = (step or run.current_step or "progress").strip()[:128]
    clean_message = (message or line or command or "Progress update.").strip()
    entry_parts = [f"[{now.isoformat(timespec='seconds')}Z]", clean_step]
    if command:
        entry_parts.append(f"command={command}")
    if clean_message:
        entry_parts.append(clean_message)
    if line and line != clean_message:
        entry_parts.append(line.rstrip())
    entry = " ".join(entry_parts)
    progress_line = line or clean_message

    if is_progress_line(progress_line):
        # B22: "percentage done" / "Chunkstore create: n%" feed the progress bar,
        # they are not journal lines.
        run.current_step = clean_step
        run.last_log_at = now
        _apply_progress_line(run, progress_line, now)
        db.add(run)
        db.commit()
        db.refresh(run)
        return run
    previous = (run.stderr_log if stream == "stderr" else run.stdout_log) or ""
    if _entry_body(previous.rsplit("\n", 1)[-1]) == _entry_body(entry):
        # B22: identical consecutive line (TASK OK, Wiping…): kept once.
        run.last_log_at = now
        _apply_progress_line(run, progress_line, now)
        db.add(run)
        db.commit()
        db.refresh(run)
        return run

    if stream == "stderr":
        run.stderr_log = _append_log(run.stderr_log, entry)
    else:
        run.stdout_log = _append_log(run.stdout_log, entry)
    run.current_step = clean_step
    run.progress_message = clean_message
    run.last_log_at = now
    _apply_progress_line(run, line or clean_message, now)
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


def assert_no_active_external_backup(db: Session) -> None:
    update_gate.assert_open(db)
    active_run = db.scalar(
        select(ExternalBackupRun)
        .where(ExternalBackupRun.status.in_([BackupRunStatus.PENDING, BackupRunStatus.RUNNING]))
        .order_by(ExternalBackupRun.started_at.desc())
        .limit(1)
    )
    if active_run is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": "Un backup externe est déjà en cours",
                "active_run_id": active_run.id,
            },
        )

    get_engine().assert_idle()


def _finish_run(
    db: Session,
    run: ExternalBackupRun,
    status_value: BackupRunStatus,
    message: str,
    *,
    return_code: int | None,
) -> None:
    run.status = status_value
    run.finished_at = datetime.utcnow()
    run.message = message
    run.progress_message = message
    run.return_code = return_code
    run.last_log_at = datetime.utcnow()
    db.add(run)
    db.commit()


def _journal_block(db: Session, run: ExternalBackupRun, step: str, text: str | None) -> None:
    """Appends the lines of a result block that are not in the journal yet,
    each one timestamped (instead of a raw block without timestamps)."""
    from app.services.run_log import _PBS_LINE_RE

    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or line in (run.stdout_log or ""):
            continue
        if _PBS_LINE_RE.match(line) or is_progress_line(line):
            continue  # PBS task lines were streamed live; progress is not journal
        append_external_backup_run_log(db, run.id, step=step, message=line)


def _merge_logs(*values: str | None) -> str | None:
    merged = "\n\n".join(value for value in values if value)
    return merged or None


def _entry_body(entry: str) -> str:
    """Log line without its leading `[timestamp]`."""
    text = entry.strip()
    if text.startswith("[") and "] " in text:
        return text.split("] ", 1)[1]
    return text


def _append_log(existing: str | None, entry: str) -> str:
    if not existing:
        return entry
    return f"{existing}\n{entry}"


def _apply_progress_text(run: ExternalBackupRun, text: str | None) -> None:
    if not text:
        return
    now = datetime.utcnow()
    for line in text.splitlines():
        _apply_progress_line(run, line, now)


def _apply_progress_line(run: ExternalBackupRun, line: str | None, now: datetime) -> None:
    update = parse_pbs_progress_line(line)
    if update.sync_started:
        # A new phase starts: the datastore creation percentage is not the sync's.
        run.progress_percent = 0.0
    if update.chunkstore_percent is not None:
        run.progress_percent = update.chunkstore_percent
    if update.progress_percent is not None:
        run.progress_percent = update.progress_percent
    if update.total_groups is not None:
        run.total_groups = update.total_groups
    if update.completed_groups is not None:
        run.completed_groups = update.completed_groups
    if update.current_group is not None:
        run.current_group = update.current_group
    if update.current_snapshot is not None:
        run.current_snapshot = update.current_snapshot
    if update.current_archive is not None:
        run.current_archive = update.current_archive
    if update.summary:
        # B23: the totals of the sync come from PBS's "Summary:" line.
        if update.downloaded_bytes is not None:
            run.downloaded_bytes = update.downloaded_bytes
        if update.current_speed is not None:
            run.current_speed = update.current_speed
    elif update.downloaded_bytes is not None and "Summary:" not in (run.stdout_log or ""):
        # Live: each "downloaded" line is one archive → cumulative transferred bytes.
        run.downloaded_bytes = (run.downloaded_bytes or 0) + update.downloaded_bytes
        if update.current_speed is not None:
            run.current_speed = update.current_speed
    if update.pbs_sync_job_id is not None:
        run.pbs_sync_job_id = update.pbs_sync_job_id
    if update.pbs_remote_id is not None:
        run.pbs_remote_id = update.pbs_remote_id
    if update.pbs_task_upid is not None:
        run.pbs_task_upid = update.pbs_task_upid
    if update.has_progress or update.task_ok or update.task_error or update.partial_failure:
        run.last_progress_at = now
        run.elapsed_seconds = max(0, int((now - run.started_at).total_seconds()))
    if update.warnings:
        existing = list(run.warning_messages or [])
        for warning in update.warnings:
            if warning not in existing:
                existing.append(warning)
        run.warning_messages = existing
    if update.failed_groups:
        existing_failed = list(run.failed_groups or [])
        seen = {(item.get("group"), item.get("reason")) for item in existing_failed}
        for failed in update.failed_groups:
            key = (failed.get("group"), failed.get("reason"))
            if key not in seen:
                existing_failed.append(failed)
                seen.add(key)
        run.failed_groups = existing_failed
    if update.partial_failure:
        summary = summarize_pbs_failure("sync failed with some errors", run.failed_groups)
        run.progress_message = summary or "Synchronisation terminée avec erreurs"
