import secrets

from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, status
from sqlalchemy import select

from app.api.dependencies import DbSession, PbsOnly
from app.auth import CurrentUser
from app.core.config import get_settings
from app.models import BackupRunStatus, ExternalDisk
from app.schemas.external_backup import DirectCopyRead, GuestRestoreRead
from app.schemas import (
    ExternalBackupRunLogRequest,
    ExternalBackupRunRead,
    ExternalBackupRunRequest,
    ExternalBackupRunSummaryRead,
)
from app.services.agent_registry import authenticate_callback, has_active_agent
from app.services.direct_backup import copies_of
from app.services.direct_contents import own_copies
from app.services.guest_restores import public, row_of
from app.services.engines import get_engine
from app.services.external_backups import (
    append_external_backup_run_log,
    cleanup_external_backup_runs,
    cleanup_external_export_objects,
    cleanup_legacy_external_export_objects,
    delete_external_backup_run,
    execute_external_backup_run,
    get_external_backup_preview,
    get_external_backup_run,
    inspect_external_export_objects,
    list_external_backup_runs,
    run_external_backup,
)
from app.services.planning_scheduler import group_filter_for

router = APIRouter(prefix="/external-backups", tags=["external-backups"])
public_callback_router = APIRouter(prefix="/external-backups", tags=["external-backups"])


@router.get("/preview/{disk_id}", dependencies=[PbsOnly])
def get_preview(disk_id: int, db: DbSession) -> dict[str, str | bool | int | None]:
    return get_external_backup_preview(db, disk_id)


@router.post("/run", response_model=ExternalBackupRunSummaryRead)
def start_run(
    payload: ExternalBackupRunRequest,
    background_tasks: BackgroundTasks,
    db: DbSession,
) -> ExternalBackupRunSummaryRead:
    run = run_external_backup(
        db,
        payload.disk_id,
        payload.confirmation,
        auto_eject_after_success=payload.auto_eject_after_success,
        verify_after_backup=payload.verify_after_backup,
        smart_override=payload.smart_override,
        group_filter=group_filter_for(payload.vm_groups),
    )
    background_tasks.add_task(execute_external_backup_run, run.id)
    disk = _disk_of(db, run)
    return _build_summary(run, disk.display_name if disk is not None else f"Disk {run.disk_id}", disk)


@router.get("/readiness/{disk_id}")
def get_readiness(disk_id: int, db: DbSession) -> dict[str, object]:
    """Ready to start an external backup on this disk? Reasons are stable codes
    (translated by the UI) with an English message."""
    engine = get_engine()
    disk = db.get(ExternalDisk, disk_id)
    if disk is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Disk not found")
    return engine.readiness(db, disk)


@router.get("/runs", response_model=list[ExternalBackupRunSummaryRead])
def get_runs(db: DbSession) -> list[ExternalBackupRunSummaryRead]:
    runs = list_external_backup_runs(db)
    disks = {
        disk.id: disk
        for disk in db.scalars(select(ExternalDisk).where(ExternalDisk.id.in_([run.disk_id for run in runs])))
    }
    return [
        _build_summary(
            run,
            disks[run.disk_id].display_name if run.disk_id in disks else f"Disk {run.disk_id}" if run.disk_id else None,
            disks.get(run.disk_id),
        )
        for run in runs
    ]


@router.delete("/runs/cleanup")
def cleanup_runs(db: DbSession, keep_last: int = 10) -> dict[str, int]:
    deleted = cleanup_external_backup_runs(db, keep_last=keep_last)
    return {"deleted": deleted, "keep_last": keep_last}


@router.post("/legacy-objects/cleanup", dependencies=[PbsOnly])
def cleanup_legacy_objects() -> dict[str, object]:
    return cleanup_legacy_external_export_objects()


@router.get("/temporary-objects/status", dependencies=[PbsOnly])
def get_temporary_objects_status() -> dict[str, object]:
    return inspect_external_export_objects()


@router.post("/temporary-objects/cleanup", dependencies=[PbsOnly])
def cleanup_temporary_objects() -> dict[str, object]:
    return cleanup_external_export_objects()


@router.get("/runs/{run_id}", response_model=ExternalBackupRunRead)
def get_run(run_id: int, db: DbSession) -> ExternalBackupRunRead:
    run = get_external_backup_run(db, run_id)
    read = ExternalBackupRunRead.model_validate(run)
    disk = _disk_of(db, run)
    copies = copies_of(db, run.id)
    if not copies and run.verify_only and run.finished_at is None and disk is not None:
        copies = own_copies(db, disk)  # direct mode: what "Verify the disk" reads
    machines = [DirectCopyRead.model_validate(copy.public()) for copy in copies]
    restoring = row_of(db, run.id) if run.restore else None
    restoration = GuestRestoreRead(**public(db, restoring)) if restoring else None
    return read.model_copy(update={**_run_extras(run, disk), "machines": machines or None, "restoration": restoration})


@router.get("/runs/{run_id}/log")
def get_run_log(run_id: int, db: DbSession) -> dict[str, object]:
    """Readable journal (progress lines removed, duplicates collapsed, PBO
    messages coded for translation, PBS lines marked) + Summary statistics."""
    from app.services.run_log import run_journal

    from app.services.settings_service import effective_settings

    run = get_external_backup_run(db, run_id)
    # The exported journal writes every time in PBO's time zone (B37).
    return {**run_journal(run, _disk_of(db, run)), "timezone": effective_settings(db).timezone}


@router.post("/runs/{run_id}/cancel", status_code=status.HTTP_202_ACCEPTED)
def cancel_run(run_id: int, db: DbSession, username: CurrentUser) -> dict[str, object]:
    """B56: cancel a backup, verification or repair at any step. The run's
    thread stops itself at the next safe point (services/run_control.py): the
    PBS task is stopped, the disk released (unmount + USB removed from the
    VM) and the run ends as "cancelled". Idempotent while the run stops."""
    from app.services import run_control

    run = get_external_backup_run(db, run_id)
    if run.status not in (BackupRunStatus.PENDING, BackupRunStatus.RUNNING):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"code": "run_not_running", "message": "This run is not running."})
    if not _cancellable(run, _disk_of(db, run), ignore_request=True):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "cancel_not_supported", "message": "This run is releasing or ejecting the disk: it can no longer be cancelled."},
        )
    if run_control.request(run.id):
        append_external_backup_run_log(db, run.id, step=run.current_step, message=f"Cancellation requested by {username}.")
    return {"run_id": run.id, "cancel_requested": True}


@router.delete("/runs/{run_id}", status_code=204)
def delete_run(run_id: int, db: DbSession) -> None:
    delete_external_backup_run(db, run_id)


def _require_run_log_token(db: DbSession, x_agent_token: str | None) -> None:
    """Registered PBS agent: its own callback token. Legacy: PBS_AGENT_TOKEN
    (only while no PBS agent is registered, since a registered agent's
    PBS_AGENT_TOKEN is the app -> agent direction)."""
    if authenticate_callback(db, x_agent_token, roles=("pbs",)) is not None:
        return
    settings = get_settings()
    legacy_token = "" if settings.pbs_agent_fingerprint else settings.pbs_agent_token
    if not legacy_token and not has_active_agent(db, "pbs"):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="PBS_AGENT_TOKEN is not configured.",
        )
    if x_agent_token is None or not legacy_token or not secrets.compare_digest(x_agent_token, legacy_token):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid agent token.")


@public_callback_router.post("/runs/{run_id}/log", response_model=ExternalBackupRunRead)
def append_run_log(
    run_id: int,
    payload: ExternalBackupRunLogRequest,
    db: DbSession,
    x_agent_token: str | None = Header(default=None),
) -> ExternalBackupRunRead:
    _require_run_log_token(db, x_agent_token)

    stream = "stderr" if payload.stderr_line else "stdout"
    run = append_external_backup_run_log(
        db,
        run_id,
        step=payload.step,
        message=payload.message,
        stream=stream,
        line=payload.stderr_line or payload.stdout_line,
        command=payload.command,
    )
    return ExternalBackupRunRead.model_validate(run)


def _disk_of(db: DbSession, run) -> ExternalDisk | None:  # noqa: ANN001
    return db.get(ExternalDisk, run.disk_id) if run.disk_id is not None else None


def _build_summary(run, disk_name: str | None, disk=None) -> ExternalBackupRunSummaryRead:  # noqa: ANN001
    return ExternalBackupRunSummaryRead(
        id=run.id,
        disk_id=run.disk_id,
        disk_name=disk_name,
        status=run.status,
        started_at=run.started_at,
        finished_at=run.finished_at,
        target_path=run.target_path,
        datastore_name=run.datastore_name,
        message=run.message,
        stdout_log=run.stdout_log,
        stderr_log=run.stderr_log,
        command_summary=run.command_summary,
        execution_cwd=run.execution_cwd,
        return_code=run.return_code,
        current_step=run.current_step,
        verify_after_backup=run.verify_after_backup,
        verify_only=run.verify_only,
        interrupted=run.interrupted,
        repair=run.repair,
        progress_message=run.progress_message,
        last_log_at=run.last_log_at,
        progress_percent=run.progress_percent,
        total_groups=run.total_groups,
        completed_groups=run.completed_groups,
        current_group=run.current_group,
        current_snapshot=run.current_snapshot,
        current_archive=run.current_archive,
        downloaded_bytes=run.downloaded_bytes,
        current_speed=run.current_speed,
        last_progress_at=run.last_progress_at,
        warning_messages=run.warning_messages,
        failed_groups=run.failed_groups,
        pbs_sync_job_id=run.pbs_sync_job_id,
        pbs_remote_id=run.pbs_remote_id,
        pbs_task_upid=run.pbs_task_upid,
        elapsed_seconds=run.elapsed_seconds,
        auto_eject_after_success=run.auto_eject_after_success,
        mode=run.mode,
        created_at=run.created_at,
        **_run_extras(run, disk),
    )


def _run_extras(run, disk) -> dict[str, object]:  # noqa: ANN001
    from app.services.run_log import datastore_pair, run_kind

    from app.services import run_control

    return {
        **datastore_pair(run, disk),
        "kind": run_kind(run, disk),
        "cancellable": _cancellable(run, disk),
        "cancel_requested": run_control.is_requested(run.id),
    }


# The end of a run (release, eject) is never interrupted: the disk is leaving.
FINISHING_STEPS = frozenset({"release", "released", "eject", "eject_flush", "ejected", "success"})


def _cancellable(run, disk, *, ignore_request: bool = False) -> bool:  # noqa: ANN001
    from app.services import run_control
    from app.services.run_log import run_kind

    if run.status not in (BackupRunStatus.PENDING, BackupRunStatus.RUNNING):
        return False
    if run_kind(run, disk) == "eject" or (run.current_step or "") in FINISHING_STEPS:
        return False
    return ignore_request or not run_control.is_requested(run.id)
