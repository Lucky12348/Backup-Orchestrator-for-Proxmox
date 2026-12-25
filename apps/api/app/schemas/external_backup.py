from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from app.models import BackupRunStatus, ExternalBackupMode
from app.schemas.base import UTCDateTimeModel


class ExternalBackupRunRequest(BaseModel):
    disk_id: int = Field(gt=0)
    confirmation: bool = False
    auto_eject_after_success: bool = False
    # Phase 5f: PBS verify of the copied snapshots; back up on a disk SMART
    # reports as failing (explicit confirmation).
    verify_after_backup: bool = False
    smart_override: bool = False
    # Only these machines ("vm/100", "ct/101"); none = all of them.
    vm_groups: list[Annotated[str, Field(pattern=r"^(vm|ct)/\d{1,9}$")]] | None = Field(default=None, max_length=500)


class DirectCopyRead(UTCDateTimeModel):
    """One VM or container of a run in direct mode."""

    group: str
    name: str | None
    # waiting | running | done | failed | cancelled | interrupted | skipped
    status: str
    started_at: datetime | None
    finished_at: datetime | None
    size_bytes: int | None
    written_bytes: int | None
    percent: float | None  # VM only: vzdump gives none for a container
    speed: str | None
    code: str | None
    reason: str | None
    # ok | damaged | read_error | unverified, None = not read back.
    verify_result: str | None
    verify_code: str | None
    verified_at: datetime | None
    excluded: list[dict[str, str]]


class GuestRestoreRead(BaseModel):
    """Restore run: the machine put back in Proxmox (direct_restore.public)."""

    copy_name: str
    guest: str
    target: str
    name: str | None
    replace: bool
    unique: bool
    # waiting | running | done | failed | cancelled | interrupted
    status: str
    percent: float | None  # VM only: Proxmox gives none for a container
    speed: str | None
    written_bytes: int | None
    size_bytes: int | None
    # After a failure: removed | left | unsure | intact | locked | lost.
    outcome: str | None
    commands: list[str]
    clean_pending: bool
    code: str | None
    reason: str | None
    url: str | None


class ExternalBackupRunRead(UTCDateTimeModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    disk_id: int | None  # None: a restore from PBS
    status: BackupRunStatus
    started_at: datetime
    finished_at: datetime | None
    target_path: str
    datastore_name: str
    message: str | None
    stdout_log: str | None
    stderr_log: str | None
    command_summary: str | None
    execution_cwd: str | None
    return_code: int | None
    current_step: str | None
    progress_message: str | None
    last_log_at: datetime | None
    progress_percent: float | None
    total_groups: int | None
    completed_groups: int | None
    current_group: str | None
    current_snapshot: str | None
    current_archive: str | None
    downloaded_bytes: int | None
    current_speed: str | None
    last_progress_at: datetime | None
    warning_messages: list[str] | None
    failed_groups: list[dict[str, str]] | None
    pbs_sync_job_id: str | None
    pbs_remote_id: str | None
    pbs_task_upid: str | None
    elapsed_seconds: int | None
    auto_eject_after_success: bool
    mode: ExternalBackupMode
    # "main → pbo-pbotesta" (eject runs only know the target).
    source_datastore: str | None = None
    target_datastore: str | None = None
    # B56: the run can be cancelled now; cancel_requested = it is stopping.
    # "backup" | "eject" (services/run_log.run_kind).
    kind: str | None = None
    cancellable: bool = False
    cancel_requested: bool = False
    # Phase 5f
    verify_after_backup: bool | None = None
    verify_only: bool | None = None
    interrupted: str | None = None
    repair: bool | None = None
    # Direct mode: the VMs and containers of the run (DirectCopy.public).
    machines: list[DirectCopyRead] | None = None
    restoration: GuestRestoreRead | None = None
    created_at: datetime


class ExternalBackupRunSummaryRead(UTCDateTimeModel):
    id: int
    disk_id: int | None  # None: a restore from PBS
    disk_name: str | None
    status: BackupRunStatus
    started_at: datetime
    finished_at: datetime | None
    target_path: str
    datastore_name: str
    message: str | None
    stdout_log: str | None
    stderr_log: str | None
    command_summary: str | None
    execution_cwd: str | None
    return_code: int | None
    current_step: str | None
    progress_message: str | None
    last_log_at: datetime | None
    progress_percent: float | None
    total_groups: int | None
    completed_groups: int | None
    current_group: str | None
    current_snapshot: str | None
    current_archive: str | None
    downloaded_bytes: int | None
    current_speed: str | None
    last_progress_at: datetime | None
    warning_messages: list[str] | None
    failed_groups: list[dict[str, str]] | None
    pbs_sync_job_id: str | None
    pbs_remote_id: str | None
    pbs_task_upid: str | None
    elapsed_seconds: int | None
    auto_eject_after_success: bool
    mode: ExternalBackupMode
    # "main → pbo-pbotesta" (eject runs only know the target).
    source_datastore: str | None = None
    target_datastore: str | None = None
    # B56: the run can be cancelled now; cancel_requested = it is stopping.
    # "backup" | "eject" (services/run_log.run_kind).
    kind: str | None = None
    cancellable: bool = False
    cancel_requested: bool = False
    # Phase 5f
    verify_after_backup: bool | None = None
    verify_only: bool | None = None
    interrupted: str | None = None
    repair: bool | None = None
    created_at: datetime


class ExternalBackupRunLogRequest(BaseModel):
    step: str | None = Field(default=None, max_length=128)
    message: str | None = None
    stdout_line: str | None = None
    stderr_line: str | None = None
    command: str | None = None
