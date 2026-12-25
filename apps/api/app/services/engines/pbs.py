"""BACKUP_MODE=pbs: the USB disk is handed to the PBS VM and PBS copies its
datastore onto it. This engine calls the existing services (disk_handoff,
external_backup_execution, post_sync, repair_run, disk_eject,
passthrough_watch…); PBS_MODE (api | agent) stays behind
`host_agent.get_pbs_agent_client()`.

`core.<name>` is on purpose: these collaborators are looked up in
`external_backups`, where the tests replace them."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ExternalBackupMode, ExternalBackupRun, ExternalDisk
from app.services import external_backups as core
from app.services import guest_restores, pbs_restore, post_sync, restore_plan
from app.services.engines.base import BackupEngine, RestoreRequest, RunContext, VerifyFailed
from app.services.external_backup_agent import AgentCommandError, AgentCompatibilityError
from app.services.pbs_progress import summarize_pbs_failure
from app.services.pbs_restore import PbsSource

# Steps from which the run may have written versions on the disk.
_WRITING_STEPS = frozenset({"sync_job", "run_export", "cleanup", "prune", "gc", "contents", "verify", "repair"})


@dataclass
class PbsRunContext(RunContext):
    service: Any = None  # ExternalBackupExecutionService
    # Snapshot keys of the disk: before the sync, then after the cleanup.
    before: list[str] | None = None
    after: list[str] | None = None

    @property
    def bridge(self) -> Any:
        bridge = getattr(self.service, "_bridge", None)
        return bridge if hasattr(bridge, "pbs_command") else core.get_external_backup_agent_bridge()


class PbsEngine(BackupEngine):
    # --- before a run -----------------------------------------------------------------
    def readiness(self, db: Session, disk: ExternalDisk) -> dict[str, Any]:
        from app.services.backup_readiness import external_backup_readiness

        return external_backup_readiness(db, disk)

    def assert_idle(self) -> None:
        bridge = core.get_external_backup_agent_bridge()
        if hasattr(bridge, "assert_external_backup_capabilities"):
            try:
                bridge.assert_external_backup_capabilities()
            except AgentCompatibilityError as exc:
                raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
        try:
            result = bridge.inspect_external_export_objects()
        except AgentCommandError as exc:
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

        payload = result.payload or {}
        active = bool(payload.get("active"))
        active_run_id = payload.get("active_run_id")
        if active:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "message": "Un backup externe est déjà en cours",
                    "active_run_id": active_run_id if isinstance(active_run_id, int) else None,
                },
            )

    def start_checks(
        self,
        db: Session,
        disk: ExternalDisk,
        *,
        source: str | None,
        group_filter: list[str] | None,
        verify_only: bool,
        repair: bool,
        confirm_lost: bool,
    ) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        reasons: list[dict[str, Any]] = []
        estimate = None
        if verify_only or repair:
            reasons.extend(core._verify_only_reasons(disk))
        if repair:
            reasons.extend(_repair_reasons(disk, confirm_lost))
        else:
            # Phase 5f: estimated copy vs free space (PBS API; unknown = no refusal).
            from app.services.capacity import check_space, space_reason

            estimate = check_space(db, disk, group_filter=group_filter, datastore=source)
            if reason := space_reason(estimate):
                reasons.append(reason)
        reasons.extend(_token_privilege_reasons(db))
        return reasons, estimate

    # Restores: from the main datastore, through Proxmox; no external disk.
    def restore_copies(self, db: Session, *, guest: str | None, disk_id: int | None) -> list[dict[str, Any]]:
        return pbs_restore.copies(db, guest=guest, disk_id=disk_id)

    def restore_preview(self, db: Session, disk: ExternalDisk | None, request: RestoreRequest) -> dict[str, Any]:
        return restore_plan.examine(db, PbsSource(), request)

    def restore_checks(self, db: Session, disk: ExternalDisk | None, request: RestoreRequest) -> dict[str, Any]:
        return restore_plan.examine(db, PbsSource(), request, final=True)

    def record_restore(self, db: Session, run: ExternalBackupRun, disk: ExternalDisk | None, request: RestoreRequest, checked: dict[str, Any]) -> None:
        guest_restores.record(db, run, PbsSource(), request, checked)

    def restore(self, ctx: PbsRunContext) -> str:
        return guest_restores.restore(ctx, PbsSource())

    def plan(self, disk: ExternalDisk | None, source: str | None) -> core.ExternalBackupPlan:
        if disk is None:  # a restore: from the datastore to the Proxmox host
            settings = core.get_settings()
            return core.ExternalBackupPlan(target_path=settings.pve_node_name, mode=ExternalBackupMode.DEDICATED, preserves_existing_data=True, source=settings.pbs_datastore)
        return replace(core.build_external_backup_plan(disk), source=source or core.get_settings().pbs_datastore)

    # --- steps of a run -----------------------------------------------------------------
    def open_run(self, db: Session, run: ExternalBackupRun, disk: ExternalDisk | None, log: Callable[..., Any]) -> PbsRunContext:
        return PbsRunContext(db, run, disk, log, service=core.get_external_backup_execution_service())

    def make_available(self, ctx: PbsRunContext) -> None:
        if ctx.disk is None:
            return
        ctx.log(step="handoff_disk", message="Handing off USB disk to PBS VM.")
        handoff_status = core.handoff_disk_to_pbs(ctx.db, ctx.disk, confirmation=True, progress=_progress(ctx))
        ctx.log(step="handoff_disk", message=handoff_status.message)
        ctx.available_message = handoff_status.message

    def prepare_and_copy(self, ctx: PbsRunContext) -> None:
        db, run, disk, log = ctx.db, ctx.run, ctx.disk, ctx.log
        if run.group_filter and core.get_settings().pbs_mode != "api":
            log(step="run_export", message="VM selection needs PBS_MODE=api: the whole datastore is copied.")

        def verify_first(store: str) -> None:
            # B46: the disk was pulled out before its datastore was
            # unmounted: check everything before copying onto it.
            db.refresh(disk)
            if not disk.verify_required:
                return
            log(step="verify", message="Verification required first: the disk was pulled out before its datastore was unmounted.")
            post_sync.verify(ctx.bridge, run, store, log, copied=None, verify_all=True, db=db, disk=disk)
            _verification_passed(db, disk)

        result = ctx.service.execute(
            before_export=verify_first,
            **({"group_filter": run.group_filter} if run.group_filter else {}),
            disk=disk,
            datastore_name=run.datastore_name,
            mode=run.mode,
            run_id=run.id,
            progress=_progress(ctx),
        )
        ctx.prepare = result.prepare
        ctx.export = result.export
        run.target_path = result.target_path
        run.pbs_sync_job_id = getattr(result, "pbs_sync_job_id", None) or run.pbs_sync_job_id
        run.pbs_remote_id = getattr(result, "pbs_remote_id", None) or run.pbs_remote_id
        run.pbs_task_upid = getattr(result, "pbs_task_upid", None) or run.pbs_task_upid
        if result.target_datastore_name:
            disk.pbs_datastore_name = result.target_datastore_name
            disk.pbs_mount_path = result.target_path
            disk.pbs_filesystem_type = "ext4"
            disk.prepared_as_pbs_datastore = True
            db.add(disk)
            db.commit()
            db.refresh(disk)
            from app.services.disks import refresh_disk_filesystem_usage_from_pbs
            refresh_disk_filesystem_usage_from_pbs(db, disk)
        ctx.store = result.target_datastore_name
        ctx.before = getattr(result, "pre_sync_snapshots", None)

    def cleanup(self, ctx: PbsRunContext) -> None:
        post_sync.cleanup(ctx.bridge, ctx.run, ctx.disk, ctx.store, ctx.log)

    def refresh_contents(self, ctx: PbsRunContext) -> None:
        ctx.after = post_sync.refresh_contents(ctx.db, ctx.bridge, ctx.run, ctx.disk, ctx.store, ctx.log)

    def verify_copied(self, ctx: PbsRunContext) -> None:
        copied, verify_all = post_sync.copied_keys(ctx.before, ctx.after)
        post_sync.verify(ctx.bridge, ctx.run, ctx.store, ctx.log, copied=copied, verify_all=verify_all, db=ctx.db, disk=ctx.disk)

    def verify_disk(self, ctx: PbsRunContext) -> str:
        """Hand-off done: reuse the disk's datastore (never format), verify every
        snapshot, refresh the contents, clear "verification recommended"."""
        from app.services.external_backup_execution import build_dedicated_datastore_name

        db, run, disk, log = ctx.db, ctx.run, ctx.disk, ctx.log
        log(step="starting", message="Verify-only run: the disk's datastore is checked, nothing is copied.")
        bridge = core.get_external_backup_agent_bridge()
        store = disk.pbs_datastore_name or build_dedicated_datastore_name(disk.serial_number)
        inspect = bridge.inspect_disk_on_pbs(disk)
        if not inspect.ok:
            raise RuntimeError(inspect.message)
        log(step="prepare_dedicated_datastore", message="Preparing or reusing dedicated PBS datastore.")
        prepared = bridge.prepare_dedicated_pbs_datastore(disk, store, run_id=run.id, reuse_only=True)
        if not prepared.ok:
            raise RuntimeError(prepared.message)
        store = str((prepared.payload or {}).get("datastore_name") or store)
        try:
            post_sync.verify(bridge, run, store, log, copied=None, verify_all=True, db=db, disk=disk)
        except VerifyFailed:
            # B47: the Release step runs even after a failed verification.
            if not run.auto_eject_after_success:
                self.release(ctx)
            raise
        post_sync.refresh_contents(db, bridge, run, disk, store, log)
        _verification_passed(db, disk)
        return f"Verification completed on `{store}`."

    def repair(self, ctx: PbsRunContext) -> str:
        from app.services.repair_run import execute_repair

        return execute_repair(ctx.db, ctx.run, ctx.disk, ctx.available_message, ctx.log)

    # --- end of a run -------------------------------------------------------------------
    def release(self, ctx: PbsRunContext) -> None:
        if ctx.disk is None:
            return
        # B45: a verification ends by releasing the disk (unmount +
        # detach, no spin-down): it is connected again, ready to use.
        from app.services import disk_eject

        disk_eject.release_disk_within_run(ctx.db, ctx.disk, ctx.run)

    def eject_within_run(self, ctx: PbsRunContext) -> None:
        from app.services import disk_eject

        if disk_eject.is_disk_auto_eject_eligible(ctx.disk):
            disk_eject.eject_disk_within_run(ctx.db, ctx.disk, ctx.run)
            return
        ctx.log(
            step="success",
            message=(
                "Automatic eject was requested, but this disk mode does not support it yet "
                "(only dedicated PBS datastore disks can be auto-ejected today)."
            ),
        )

    def release_cancelled(self, ctx: PbsRunContext) -> None:
        """B56: the PBS task of the run is already stopped (wait_for_task);
        release the disk (unmount on PBS, USB removed from the VM) so it is back
        on the host. A clean unmount leaves a consistent datastore
        (sync-level=file; finished versions are kept, PBS drops the one it was
        copying): no verification is required. Only a failed release after
        something was written recommends one."""
        from app.services import disk_eject

        db, run, disk = ctx.db, ctx.run, ctx.disk
        if disk is None:
            return
        wrote = bool(run.pbs_task_upid) or (run.current_step or "") in _WRITING_STEPS
        released = True
        if disk.pbs_handoff_slot:
            released = disk_eject.release_disk_within_run(db, disk, run, datastore_may_be_missing=True)
            db.refresh(run)
            db.refresh(disk)
        if not released and wrote:
            disk.verify_recommended = True
            db.add(disk)

    def end_run(self, ctx: PbsRunContext) -> None:
        """B43: a disk no longer handed to PBS has no open USB mapping."""
        if ctx.disk is None or ctx.disk.pbs_handoff_slot:
            return
        from app.models import PbsUsbMapping

        for row in ctx.db.scalars(select(PbsUsbMapping).where(PbsUsbMapping.disk_id == ctx.disk.id, PbsUsbMapping.released_at.is_(None))):
            row.released_at = datetime.utcnow()
            row.release_reason = "run_end"

    def failure_summary(self, run: ExternalBackupRun, text: str) -> str | None:
        return summarize_pbs_failure(text, run.failed_groups)

    # --- outside a run ------------------------------------------------------------------
    def eject(self, db: Session, disk_id: int) -> ExternalDisk:
        from app.services.disk_eject import eject_dedicated_external_disk

        return eject_dedicated_external_disk(db, disk_id)

    def read_contents(self, db: Session, disk: ExternalDisk) -> None:
        """Reads the disk's snapshots in PBS now (its datastore must be mounted)."""
        from app.services.disk_contents import store_contents
        from app.services.host_agent import HostAgentError, get_pbs_agent_client

        if not disk.pbs_datastore_name:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"code": "contents_no_datastore", "message": "This disk holds no PBO datastore."})
        client = get_pbs_agent_client()
        try:
            result = client.post("/list-datastore-snapshots", {"datastore_name": disk.pbs_datastore_name})
        except HostAgentError as exc:
            code = (exc.payload or {}).get("error_code") if isinstance(exc.payload, dict) else None
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "contents_not_mounted" if code == "datastore_not_mounted" else "contents_unavailable", "message": str(exc)},
            ) from exc
        store_contents(db, disk, (result.payload or {}).get("snapshots") or [])

    def disk_pulled(self, db: Session, disk: ExternalDisk) -> None:
        from app.services import passthrough_watch

        passthrough_watch.handle_pulled(db, disk, reason="mounted_on_pbs")

    async def watch(self, session_factory: Callable[[], Session]) -> None:
        """Phase 5f.2: disks handed to the PBS VM still plugged in? + orphan usbN at
        start. And the restores a stop of PBO interrupted."""
        from app.services import passthrough_watch

        await asyncio.gather(passthrough_watch.watch(session_factory), guest_restores.watch(session_factory))


def _progress(ctx: PbsRunContext) -> Callable[..., None]:
    return lambda step, message, line=None: ctx.log(step=step, message=message, line=line)


def _token_privilege_reasons(db: Session) -> list[dict[str, object]]:
    """PBS_MODE=api: the PBO token must hold every privilege of the disk path
    (services/pbs_permissions.py); unknown = no refusal."""
    from app.services.settings_service import effective_settings

    settings = effective_settings(db)
    if settings.pbs_mode != "api" or not settings.pbs_api_url or not settings.pbs_token_id:
        return []
    from app.services import pbs_permissions
    from app.services.pbs_client import PBSClient

    found = pbs_permissions.check(settings, PBSClient(settings))
    return [found] if found else []


def _repair_reasons(disk: ExternalDisk, confirm_lost: bool) -> list[dict[str, object]]:
    damaged = disk.damaged_snapshots or []
    if not damaged:
        return [{"code": "repair_nothing", "message": "No damaged version is recorded on this disk."}]
    lost = [item for item in damaged if item.get("in_source") is False]
    if lost and not confirm_lost:
        return [
            {
                "code": "repair_confirm_lost",
                "message": "Some damaged versions no longer exist in the source: they only exist, damaged, on this disk. Confirm their deletion.",
                "lost": [f"{item['group']} {item['time']}" for item in lost],
            }
        ]
    return []


def _verification_passed(db: Session, disk: ExternalDisk) -> None:
    """A full verification succeeded: nothing required, nothing damaged."""
    from app.services import disk_guards

    disk_guards.clear_verify_recommended(disk)
    disk.verify_required = None
    disk.damaged_snapshots = None
    db.add(disk)
    db.commit()
