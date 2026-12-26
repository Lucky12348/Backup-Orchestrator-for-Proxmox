"""Can an external backup start on this disk right now, and if not, why?

`GET /api/v1/external-backups/readiness/{disk_id}` replaces the old front-end
guess (which looked for a PBS *agent* even in `PBS_MODE=api`). Each reason has
a stable `code` (translated by the UI) and an English `message`. The checks
mirror what `run_external_backup` / `assert_external_backup_capabilities`
enforce, so a "ready" button does not fail at the first step.

Agent version probes are cached briefly: the Disks page asks for every disk.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.backup_run import BackupRunStatus
from app.models.external_backup_run import ExternalBackupRun
from app.models.external_disk import ExternalDisk
from app.services import update_gate
from app.services.disk_events import is_ejected, min_disk_size_gib, reject_reason
from app.services.external_backup_agent import (
    REQUIRED_HOST_CAPABILITIES,
    REQUIRED_PBS_CAPABILITIES,
)
from app.services.host_agent import HostAgentClient
from app.services.settings_service import effective_settings, stored_secret

VERSION_CACHE_SECONDS = 30.0

_cache_lock = threading.Lock()
_version_cache: dict[tuple[str, str], tuple[float, dict[str, Any] | None, str | None]] = {}


def reset_version_cache() -> None:
    with _cache_lock:
        _version_cache.clear()


def _cached_version(key: tuple[str, str], fetch: Callable[[], dict[str, Any]]) -> tuple[dict[str, Any] | None, str | None]:
    now = time.monotonic()
    with _cache_lock:
        cached = _version_cache.get(key)
        if cached and now - cached[0] < VERSION_CACHE_SECONDS:
            return cached[1], cached[2]
    try:
        payload, error = fetch(), None
    except Exception as exc:  # noqa: BLE001 — any failure means "not reachable"
        payload, error = None, str(exc)
    with _cache_lock:
        _version_cache[key] = (now, payload, error)
    return payload, error


def _missing(payload: dict[str, Any] | None, required: set[str]) -> list[str]:
    capabilities = payload.get("capabilities") if isinstance(payload, dict) else None
    if not isinstance(capabilities, list):
        return sorted(required)
    return sorted(required - {str(item) for item in capabilities})


def _reason(code: str, message: str, **params: Any) -> dict[str, Any]:
    return {"code": code, "message": message, **params}


_REJECT_MESSAGES = {
    "zero_size": "The disk reports a size of 0 (cable, port or enclosure problem).",
    "too_small": "The disk is smaller than the minimum size for a PBS datastore.",
    "operator": "The disk was rejected by the operator.",
}


def local_disk_reasons(db: Session, disk: ExternalDisk, *, smart_override: bool = False) -> list[dict[str, Any]]:
    """The checks that need no network call: the disk itself and the other
    runs. `run_external_backup` refuses with them too (409, no run created)."""
    reasons: list[dict[str, Any]] = []
    if update_gate.current(db) is not None:
        reasons.append(_reason(update_gate.CODE, update_gate.MESSAGE))
    if disk.smart_status == "danger" and not smart_override:
        # Phase 5f: SMART failing = blocked unless explicitly confirmed.
        details = disk.smart_details if isinstance(disk.smart_details, dict) else {}
        reasons.append(
            _reason(
                "smart_failed",
                "SMART reports this disk as failing: confirm explicitly to back up on it anyway.",
                overridable=True,
                smart_reasons=details.get("reasons") or [],
            )
        )
    rejected = reject_reason(disk)
    if rejected:
        reasons.append(
            _reason(f"disk_{rejected}", _REJECT_MESSAGES[rejected], min_size_gb=min_disk_size_gib(), size_gb=disk.capacity_gb)
        )
    if is_ejected(disk):
        # B25: safely ejected, still plugged in: unplug and plug it back first.
        reasons.append(_reason("disk_ejected", "The disk was ejected: reactivate it, or unplug it and plug it back in.", reactivable=True))
    elif not disk.connected:
        reasons.append(_reason("disk_not_connected", "The disk is not plugged in."))
    if not disk.trusted:
        reasons.append(_reason("disk_not_approved", "The disk is not approved for backups yet."))
    active = db.scalar(
        select(ExternalBackupRun.id)
        .where(ExternalBackupRun.status.in_([BackupRunStatus.PENDING, BackupRunStatus.RUNNING]))
        .limit(1)
    )
    if active is not None:
        reasons.append(_reason("run_active", "An external backup is already running.", run_id=active))
    # Phase 6c: verdict of the last datastore check (no PBS call here).
    from app.services import datastore_health

    health = datastore_health.read_health(db)
    if datastore_health.source_missing(health):
        reasons.append(
            _reason(
                "source_datastore_missing",
                f"The source datastore `{health['source']['name']}` no longer exists on PBS: choose another one.",
                datastore=health["source"]["name"],
            )
        )
    state = datastore_health.disk_state(health, disk.id) or {}
    if state.get("state") == "conflict":
        reasons.append(
            _reason(
                "pbs_datastore_conflict",
                f"A PBS datastore `{state.get('datastore')}` exists but was not created by PBO: nothing is done automatically.",
                datastore=state.get("datastore"),
            )
        )
    elif state.get("state") == "config_missing" and not state.get("recoverable"):
        reasons.append(
            _reason(
                "pbs_config_missing",
                f"The PBS configuration of `{state.get('datastore')}` is missing and PBO cannot re-create it safely.",
                datastore=state.get("datastore"),
            )
        )
    return reasons


def external_backup_readiness(
    db: Session,
    disk: ExternalDisk,
    *,
    host_client: HostAgentClient | None = None,
    pbs_client: Any | None = None,
) -> dict[str, Any]:
    settings = effective_settings(db)
    mode = settings.pbs_mode
    reasons: list[dict[str, Any]] = []
    pbs_api_client: Any | None = None
    guest_warning: dict[str, Any] | None = None

    reasons.extend(local_disk_reasons(db, disk))

    # --- Proxmox VE + host agent (USB passthrough) -----------------------------------------
    pve_secret = stored_secret(db, "PVE_API_TOKEN_SECRET") or settings.pve_api_token_secret
    if not (settings.pve_api_url and settings.pve_api_token_id and pve_secret):
        reasons.append(_reason("pve_not_configured", "Proxmox VE is not connected."))
    if not settings.pbs_execution_vm_id:
        reasons.append(_reason("pbs_vm_not_set", "The PBS VM (USB passthrough target) is not set."))
    if not settings.host_agent_base_url:
        reasons.append(_reason("host_agent_missing", "No host agent is installed."))
    else:
        client = host_client or HostAgentClient(
            base_url=settings.host_agent_base_url,
            token=settings.host_agent_token,
            timeout_seconds=min(settings.host_agent_timeout_seconds, 10.0),
            label="Host agent",
            fingerprint=settings.host_agent_fingerprint,
        )
        payload, error = _cached_version(("host", settings.host_agent_base_url), client.get_version)
        if error is None and settings.pbs_execution_vm_id:
            # B41: dead mounts in the PBS VM are only checked through its guest agent.
            from app.services import stale_mounts

            guest = stale_mounts.guest_agent_status(settings, client=client)
            if guest is not None and not guest["active"]:
                guest_warning = _reason(
                    "pbs_guest_agent_missing",
                    "The QEMU guest agent of the PBS VM does not answer: stale mounts left by a disk pulled out cannot be checked.",
                    vmid=settings.pbs_execution_vm_id,
                    enabled=guest["enabled"],
                    commands=stale_mounts.guest_agent_commands(int(settings.pbs_execution_vm_id)),
                )
        if error is not None:
            reasons.append(_reason("host_agent_unreachable", f"The host agent does not answer: {error}"))
        elif missing := _missing(payload, set(REQUIRED_HOST_CAPABILITIES)):
            reasons.append(
                _reason("host_agent_outdated", f"The host agent is too old (missing: {', '.join(missing)}).", missing=missing)
            )

    # --- PBS side: REST API or legacy PBS agent ------------------------------------------
    if mode == "api":
        secret = stored_secret(db, "PBS_TOKEN_SECRET") or settings.pbs_token_secret
        if not (settings.pbs_api_url and settings.pbs_token_id and secret):
            reasons.append(_reason("pbs_not_configured", "PBS is not connected."))
        elif not settings.pbs_datastore:
            reasons.append(_reason("pbs_datastore_missing", "No source PBS datastore is selected."))
        else:
            from app.services.pbs_api_backend import PBSApiBackend

            backend = pbs_client or PBSApiBackend(settings)
            payload, error = _cached_version(("pbs-api", settings.pbs_api_url), backend.get_version)
            if error is not None:
                reasons.append(_reason("pbs_unreachable", f"The PBS API does not answer: {error}"))
            else:
                pbs_api_client = getattr(backend, "client", None)
                if pbs_api_client is not None:
                    # Effective privileges of the token (GET /access/permissions).
                    from app.services import pbs_permissions

                    if missing := pbs_permissions.check(settings, pbs_api_client):
                        reasons.append(missing)
    else:
        if not settings.pbs_agent_base_url:
            reasons.append(_reason("pbs_agent_missing", "PBS_MODE=agent but no PBS agent is configured."))
        else:
            client = pbs_client or HostAgentClient(
                base_url=settings.pbs_agent_base_url,
                token=settings.pbs_agent_token,
                timeout_seconds=min(settings.pbs_agent_timeout_seconds, 10.0),
                label="PBS agent",
                fingerprint=settings.pbs_agent_fingerprint,
            )
            payload, error = _cached_version(("pbs-agent", settings.pbs_agent_base_url), client.get_version)
            if error is not None:
                reasons.append(_reason("pbs_agent_unreachable", f"The PBS agent does not answer: {error}"))
            elif missing := _missing(payload, set(REQUIRED_PBS_CAPABILITIES)):
                reasons.append(
                    _reason("pbs_agent_outdated", f"The PBS agent is too old (missing: {', '.join(missing)}).", missing=missing)
                )

    # Phase 5f: estimated copy vs free space (refused when known too small),
    # and non-blocking warnings shown at launch.
    from app.services import capacity, disk_profile

    estimate = None
    if pbs_api_client is not None:
        estimate = capacity.check_space(db, disk, client=pbs_api_client)
        if reason := capacity.space_reason(estimate):
            reasons.append(reason)
    warnings: list[dict[str, Any]] = [guest_warning] if guest_warning else []
    if disk_profile.is_usb2(disk):
        warnings.append(_reason("usb2_slow", "USB 2.0 link: the copy will be about 10× slower.", speed_mbps=disk.usb_speed_mbps))
    if disk.smart_status == "warning":
        warnings.append(_reason("smart_warning", "SMART: this disk should be watched (reallocated sectors, errors)."))
    if disk.verify_required:
        warnings.append(_reason("verify_required_first", "The disk was pulled out before its datastore was unmounted: this backup starts with a full verification."))
    if disk.verify_recommended:
        warnings.append(_reason("verify_recommended", "The disk was unplugged without eject: a PBS verify is recommended."))
    return {
        "disk_id": disk.id,
        "ready": not reasons,
        "pbs_mode": mode,
        "reasons": reasons,
        "warnings": warnings,
        "estimate": estimate,
        "smart_status": disk.smart_status,
    }


def direct_agent_reasons(db: Session, disk: ExternalDisk) -> list[dict[str, Any]]:
    """BACKUP_MODE=direct: what every run needs, Proxmox, the host agent and a
    prepared disk."""
    from app.services.direct_disks import CAPABILITY, CLEAN_CAPABILITY, VERIFY_CAPABILITY

    settings = effective_settings(db)
    reasons: list[dict[str, Any]] = []
    if not (settings.pve_api_url and settings.pve_api_token_id and (stored_secret(db, "PVE_API_TOKEN_SECRET") or settings.pve_api_token_secret)):
        reasons.append(_reason("pve_not_configured", "Proxmox VE is not connected."))
    if not settings.host_agent_base_url:
        reasons.append(_reason("host_agent_missing", "No host agent is installed."))
    else:
        client = HostAgentClient(
            base_url=settings.host_agent_base_url,
            token=settings.host_agent_token,
            timeout_seconds=min(settings.host_agent_timeout_seconds, 10.0),
            label="Host agent",
            fingerprint=settings.host_agent_fingerprint,
        )
        payload, error = _cached_version(("host", settings.host_agent_base_url), client.get_version)
        if error is not None:
            reasons.append(_reason("host_agent_unreachable", f"The host agent does not answer: {error}"))
        elif missing := _missing(payload, {CAPABILITY, CLEAN_CAPABILITY, VERIFY_CAPABILITY}):
            reasons.append(_reason("host_agent_outdated", f"The host agent is too old (missing: {', '.join(missing)}).", missing=missing))
    if disk.direct is None or disk.direct.state == "unprepared" or not disk.direct.storage_id:
        reasons.append(_reason("disk_not_prepared", "The disk is not prepared."))
    return reasons


def direct_backup_checks(
    db: Session, disk: ExternalDisk, group_filter: list[str] | None = None, *, verify_only: bool = False
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any] | None]:
    """BACKUP_MODE=direct: (refusals, warnings, estimate) of a backup, besides
    `local_disk_reasons`. A disk that is locked or not mounted is not a refusal:
    the run mounts it."""
    from app.services import direct_contents

    if reasons := direct_agent_reasons(db, disk):  # nothing to ask Proxmox about yet
        return reasons, [], None
    if verify_only:
        return direct_contents.verify_reasons(db, disk), [], None
    return direct_contents.start_reasons(db, disk, group_filter)


def direct_disk_readiness(db: Session, disk: ExternalDisk) -> dict[str, Any]:
    """BACKUP_MODE=direct: same answer as `external_backup_readiness`, about a
    disk kept on the Proxmox host."""
    from app.services import disk_profile

    # Preparing a disk is what approves it: said once, by `disk_not_prepared`.
    local = [reason for reason in local_disk_reasons(db, disk) if reason["code"] != "disk_not_approved"]
    reasons, warnings, estimate = direct_backup_checks(db, disk)
    reasons = [*local, *reasons]
    if disk_profile.is_usb2(disk):
        warnings.append(_reason("usb2_slow", "USB 2.0 link: the copy will be about 10× slower.", speed_mbps=disk.usb_speed_mbps))
    if disk.smart_status == "warning":
        warnings.append(_reason("smart_warning", "SMART: this disk should be watched (reallocated sectors, errors)."))
    if disk.verify_recommended:
        warnings.append(_reason("verify_recommended", "The disk was unplugged without eject: verify the backups it holds."))
    return {
        "disk_id": disk.id,
        "ready": not reasons,
        "pbs_mode": None,
        "reasons": reasons,
        "warnings": warnings,
        "estimate": estimate,
        "smart_status": disk.smart_status,
    }
