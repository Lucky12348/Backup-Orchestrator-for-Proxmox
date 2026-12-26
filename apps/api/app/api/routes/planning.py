import logging
import re
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import select

from app.api.dependencies import DbSession
from app.models import (
    ExternalDisk,
    ScheduledBackupEvent,
    ScheduledBackupRun,
    ScheduledBackupRunStatus,
)
from app.schemas import (
    DiskPlanningRead,
    PlanningOverviewRead,
    ScheduledBackupEventCreate,
    ScheduledBackupEventRead,
    ScheduledBackupEventUpdate,
    ScheduledBackupRunRead,
    ScheduledOccurrenceSkip,
    UnplannedAssetRead,
)
from app.services.disk_eject import is_disk_auto_eject_eligible
from app.services.engines import get_engine
from app.services.disk_identity import (
    disk_matches_serial,
    serial_aliases,
    serials_match,
)
from app.services.planning import (
    get_disk_planning,
    get_planning_overview,
    get_unplanned_assets,
)
from app.services.planning_scheduler import (
    NOT_STARTED_STATUSES,
    OccurrenceNotSkippableError,
    PlanningRunActiveError,
    cancel_planning_run,
    confirm_planning_run,
    delete_planning,
    planning_lock,
    run_disk_serial,
    run_event_now,
    skip_occurrence,
    skippable_occurrence,
    upcoming_disks,
    update_planning,
)

router = APIRouter(prefix="/planning", tags=["planning"])
logger = logging.getLogger(__name__)
ACTIVE_RUN_STATUSES = (*NOT_STARTED_STATUSES, ScheduledBackupRunStatus.RUNNING)
AUTO_EJECT_UNSUPPORTED_DETAIL = "L'auto-éjection planifiée est disponible uniquement pour les disques dédiés PBS."


@router.get("/disks", response_model=list[DiskPlanningRead])
def get_planning_disks(db: DbSession) -> list[DiskPlanningRead]:
    return [DiskPlanningRead(**summary.__dict__) for summary in get_disk_planning(db)]


@router.get("/unplanned-assets", response_model=list[UnplannedAssetRead])
def get_unplanned(db: DbSession) -> list[UnplannedAssetRead]:
    return [
        UnplannedAssetRead(
            vm_id=vm.id,
            name=vm.name,
            vm_type=vm.vm_type,
            size_gb=vm.size_gb,
            critical=vm.critical,
        )
        for vm in get_unplanned_assets(db)
    ]


@router.get("/overview", response_model=PlanningOverviewRead)
def get_overview(db: DbSession) -> PlanningOverviewRead:
    return PlanningOverviewRead(**get_planning_overview(db).__dict__)


@router.get("/events", response_model=list[ScheduledBackupEventRead])
def list_events(db: DbSession) -> list[ScheduledBackupEventRead]:
    events = list(
        db.scalars(
            select(ScheduledBackupEvent)
            .where(ScheduledBackupEvent.deleted_at.is_(None))
            .order_by(ScheduledBackupEvent.window_starts_at.asc())
        )
    )
    return [_event_read(db, event) for event in events]


def _event_timezone(db: DbSession, value: str | None) -> str:
    """Explicit zone (validated) or the app zone. Existing events keep theirs."""
    from app.core.timezones import InvalidTimezoneError, validate_timezone
    from app.services.settings_service import effective_settings

    try:
        return validate_timezone(value or effective_settings(db).timezone)
    except InvalidTimezoneError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


VM_GROUP_RE = re.compile(r"^(vm|ct)/\d{1,9}$")


def _coded(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


def _normalize_planning(values: dict, current: ScheduledBackupEvent | None = None) -> dict:
    """Rotation (first disk = disk_serial), VM/CT groups and the interval."""
    starts_at = values.get("window_starts_at")
    if starts_at is not None and starts_at.tzinfo is not None:
        values["window_starts_at"] = starts_at.astimezone(timezone.utc).replace(tzinfo=None)  # stored as naive UTC
    if "rotation_disk_serials" in values:
        serials: list[str] = []
        for item in values["rotation_disk_serials"] or []:
            serial = str(item).strip()
            if serial and serial not in serials:
                serials.append(serial)
        values["rotation_disk_serials"] = serials or None
        if serials:
            values["disk_serial"] = serials[0]
    if "vm_groups" in values:
        groups = sorted({str(item).strip().lower() for item in values["vm_groups"] or [] if str(item).strip()})
        bad = [group for group in groups if not VM_GROUP_RE.match(group)]
        if bad:
            raise _coded(422, "planning_vm_group_invalid", f"Invalid VM/CT group: {', '.join(bad)} (expected vm/<id> or ct/<id>).")
        values["vm_groups"] = groups or None
    if "recurrence_config" in values and values["recurrence_config"] is not None:
        config = dict(values["recurrence_config"])
        try:
            interval = int(config.get("interval") or 1)
        except (TypeError, ValueError):
            interval = 0
        if not 1 <= interval <= 52:
            raise _coded(422, "planning_interval_invalid", "The interval must be between 1 and 52.")
        config["interval"] = interval
        weekdays = config.get("weekdays")
        if weekdays is not None:
            try:
                days = sorted({int(day) for day in weekdays})
            except (TypeError, ValueError):
                days = [-1]
            if not days or any(day < 0 or day > 6 for day in days):
                raise _coded(422, "planning_weekdays_invalid", "Choose at least one day of the week.")
            config["weekdays"] = days
        values["recurrence_config"] = config
    if not (values.get("disk_serial") or (current.disk_serial if current else "")):
        raise _coded(422, "planning_disk_required", "Choose at least one disk.")
    return values


def _all_serials(values: dict, current: ScheduledBackupEvent | None = None) -> list[str]:
    rotation = values.get("rotation_disk_serials", current.rotation_disk_serials if current else None) or []
    first = values.get("disk_serial", current.disk_serial if current else None)
    return list(dict.fromkeys([*([first] if first else []), *rotation]))


@router.post("/events", response_model=ScheduledBackupEventRead)
def create_event(payload: ScheduledBackupEventCreate, db: DbSession) -> ScheduledBackupEventRead:
    data = _normalize_planning(payload.model_dump())
    for serial in _all_serials(data):
        _validate_auto_eject_configuration(db, serial, data["auto_eject_after_success"])
    now = datetime.utcnow()
    data["timezone"] = _event_timezone(db, data.get("timezone"))
    event = ScheduledBackupEvent(
        **data,
        created_at=now,
        updated_at=now,
    )
    db.add(event)
    db.commit()
    db.refresh(event)
    return _event_read(db, event)


@router.get("/events/{event_id}", response_model=ScheduledBackupEventRead)
def get_event(event_id: int, db: DbSession) -> ScheduledBackupEventRead:
    return _event_read(db, _live_event(db, event_id))


def _live_event(db, event_id: int) -> ScheduledBackupEvent:
    event = db.get(ScheduledBackupEvent, event_id)
    if event is None or event.deleted_at is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Scheduled event not found")
    return event


@router.patch("/events/{event_id}", response_model=ScheduledBackupEventRead)
def update_event(event_id: int, payload: ScheduledBackupEventUpdate, db: DbSession) -> ScheduledBackupEventRead:
    with planning_lock:
        event = _live_event(db, event_id)
        values = _normalize_planning(payload.model_dump(exclude_unset=True), event)
        if "timezone" in values:
            values["timezone"] = _event_timezone(db, values["timezone"])
        for serial in _all_serials(values, event):
            _validate_auto_eject_configuration(
                db, serial, values.get("auto_eject_after_success", event.auto_eject_after_success)
            )
        update_planning(db, event, values)
    db.refresh(event)
    return _event_read(db, event)


@router.delete("/events/{event_id}", status_code=204)
def delete_event(event_id: int, db: DbSession) -> None:
    with planning_lock:
        event = _live_event(db, event_id)
        try:
            delete_planning(db, event)
        except PlanningRunActiveError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "planning_run_active", "message": str(exc), "run_id": exc.backup_run_id},
            ) from exc
    logger.info("planning event soft-deleted event_id=%s", event_id)


@router.get("/agenda")
def get_agenda(
    db: DbSession,
    start: datetime = Query(..., description="Visible range start (ISO, UTC)"),
    end: datetime = Query(..., description="Visible range end (ISO, UTC)"),
    proxmox: bool = Query(default=False, description="Include the Proxmox VE backup jobs (read only)"),
) -> dict:
    """Calendar items (planned occurrences, manual runs, Proxmox jobs) — Phase 6."""
    from app.services.agenda import build_agenda
    from app.services.settings_service import effective_settings

    start_utc = start.astimezone(timezone.utc).replace(tzinfo=None) if start.tzinfo else start
    end_utc = end.astimezone(timezone.utc).replace(tzinfo=None) if end.tzinfo else end
    if end_utc < start_utc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="end must be on or after start")
    if (end_utc - start_utc).days > 400:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="agenda range cannot exceed 400 days")
    return build_agenda(db, start_utc, end_utc, include_proxmox=proxmox, zone_name=effective_settings(db).timezone)


@router.get("/runs", response_model=list[ScheduledBackupRunRead])
def list_runs(db: DbSession) -> list[ScheduledBackupRunRead]:
    runs = list(db.scalars(select(ScheduledBackupRun).order_by(ScheduledBackupRun.window_starts_at.desc()).limit(100)))
    return [_run_read(db, run) for run in runs]


@router.post("/events/{event_id}/run-now", response_model=ScheduledBackupRunRead)
def run_now(event_id: int, db: DbSession) -> ScheduledBackupRunRead:
    try:
        with planning_lock:
            run = run_event_now(db, event_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return _run_read(db, run)


@router.post("/events/{event_id}/skip", response_model=ScheduledBackupEventRead)
def skip_next(event_id: int, payload: ScheduledOccurrenceSkip, db: DbSession) -> ScheduledBackupEventRead:
    """Cancel one occurrence (`skip_occurrence_at` of the planning)."""
    scheduled_for = payload.scheduled_for
    if scheduled_for.tzinfo is not None:
        scheduled_for = scheduled_for.astimezone(timezone.utc).replace(tzinfo=None)
    with planning_lock:
        event = _live_event(db, event_id)
        try:
            skip_occurrence(db, event, scheduled_for)
        except OccurrenceNotSkippableError as exc:
            raise _coded(409, exc.code, str(exc)) from exc
    return _event_read(db, event)


@router.post("/runs/{run_id}/confirm", response_model=ScheduledBackupRunRead)
def confirm_run(run_id: int, db: DbSession) -> ScheduledBackupRunRead:
    try:
        with planning_lock:
            run = confirm_planning_run(db, run_id)
    except ValueError as exc:
        raise _coded(409, "planning_run_not_waiting", str(exc)) from exc
    return _run_read(db, run)


@router.post("/runs/{run_id}/cancel", response_model=ScheduledBackupRunRead)
def cancel_run(run_id: int, db: DbSession) -> ScheduledBackupRunRead:
    try:
        with planning_lock:
            run = cancel_planning_run(db, run_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return _run_read(db, run)


def _event_read(db, event: ScheduledBackupEvent) -> ScheduledBackupEventRead:
    now = datetime.utcnow()
    active_run = db.scalar(
        select(ScheduledBackupRun)
        .where(
            ScheduledBackupRun.event_id == event.id,
            ScheduledBackupRun.status.in_(ACTIVE_RUN_STATUSES),
        )
        # A running one first: it decides what can be done with the planning.
        .order_by((ScheduledBackupRun.status != ScheduledBackupRunStatus.RUNNING), ScheduledBackupRun.window_starts_at.asc())
        .limit(1)
    )
    last_backup_run_id = db.scalar(
        select(ScheduledBackupRun.backup_run_id)
        .where(ScheduledBackupRun.event_id == event.id, ScheduledBackupRun.backup_run_id.is_not(None))
        .order_by(ScheduledBackupRun.started_at.desc(), ScheduledBackupRun.id.desc())
        .limit(1)
    )
    upcoming = upcoming_disks(db, event, now)
    return ScheduledBackupEventRead(
        **{
            **event.__dict__,
            "next_occurrence_at": upcoming[0][0] if upcoming else None,
            "next_disk_serial": upcoming[0][1] if upcoming else None,
            "upcoming_disks": [{"disk_serial": serial, "scheduled_for": at} for at, serial in upcoming],
            "skip_occurrence_at": skippable_occurrence(db, event, now),
            "last_backup_run_id": last_backup_run_id,
            "active_run": _run_read(db, active_run) if active_run is not None else None,
        }
    )


def _run_read(db, run: ScheduledBackupRun) -> ScheduledBackupRunRead:
    event = db.get(ScheduledBackupEvent, run.event_id)
    return ScheduledBackupRunRead(
        **{
            **run.__dict__,
            "event_title": event.title if event else None,
            "disk_serial": (run_disk_serial(event, run) if event else run.disk_serial),
        }
    )


def _validate_auto_eject_configuration(db, disk_serial: str, auto_eject_after_success: bool) -> None:
    if not auto_eject_after_success or not get_engine().uses_pbs:
        return  # direct mode: the run ejects any disk it has mounted
    disk = _find_disk_by_event_serial(db, disk_serial)
    if disk is None or not is_disk_auto_eject_eligible(disk):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=AUTO_EJECT_UNSUPPORTED_DETAIL)


def _find_disk_by_event_serial(db, event_serial: str) -> ExternalDisk | None:
    exact = db.scalar(select(ExternalDisk).where(ExternalDisk.serial_number == event_serial).limit(1))
    if exact is not None:
        return exact

    event_aliases = set(serial_aliases(event_serial))
    for disk in db.scalars(select(ExternalDisk)):
        if disk_matches_serial(disk, event_serial):
            return disk
        if serials_match(disk.serial_number, event_serial):
            return disk
        if disk.reported_serial_number and serials_match(disk.reported_serial_number, event_serial):
            return disk
        disk_aliases = set(disk.serial_aliases or [])
        if disk.canonical_serial_number:
            disk_aliases.add(disk.canonical_serial_number)
        if event_aliases & disk_aliases:
            return disk
    return None
