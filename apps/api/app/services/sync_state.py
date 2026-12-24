from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, TypeVar

import httpx

from app.core.config import BACKUP_MODE_PBS, Settings, get_settings
from app.db.session import SessionLocal
from app.services.pbs_sync import PBSSyncSummary, sync_pbs_inventory
from app.services.proxmox_sync import ProxmoxSyncSummary, sync_proxmox_inventory

logger = logging.getLogger(__name__)


@dataclass
class IntegrationSyncState:
    last_sync_at: datetime | None = None
    sync_running: bool = False
    last_error: str | None = None


_proxmox_state = IntegrationSyncState()
_pbs_state = IntegrationSyncState()
_proxmox_lock = threading.Lock()
_pbs_lock = threading.Lock()
T = TypeVar("T")


def get_proxmox_sync_state() -> IntegrationSyncState:
    return _proxmox_state


def get_pbs_sync_state() -> IntegrationSyncState:
    return _pbs_state


def run_proxmox_sync_guarded() -> ProxmoxSyncSummary | None:
    return _run_guarded(_proxmox_lock, _proxmox_state, _sync_proxmox)


def run_pbs_sync_guarded() -> PBSSyncSummary | None:
    return _run_guarded(_pbs_lock, _pbs_state, _sync_pbs)


def trigger_auto_sync_if_stale(settings: Settings | None = None) -> dict[str, bool | IntegrationSyncState]:
    current_settings = settings or get_settings()
    if not current_settings.auto_sync_enabled:
        return {"enabled": False, "proxmox_triggered": False, "pbs_triggered": False}

    proxmox_triggered = _start_if_stale(
        _proxmox_lock,
        _proxmox_state,
        current_settings.proxmox_sync_interval_seconds,
        run_proxmox_sync_guarded,
    )
    # The PBS inventory (and its datastore checks) belongs to the "pbs" mode.
    pbs_triggered = current_settings.backup_mode == BACKUP_MODE_PBS and _start_if_stale(
        _pbs_lock,
        _pbs_state,
        current_settings.pbs_sync_interval_seconds,
        run_pbs_sync_guarded,
    )
    return {
        "enabled": True,
        "proxmox_triggered": proxmox_triggered,
        "pbs_triggered": pbs_triggered,
    }


def _start_if_stale(
    lock: threading.Lock,
    state: IntegrationSyncState,
    interval_seconds: int,
    target: Callable[[], object],
) -> bool:
    with lock:
        if state.sync_running:
            return False
        if state.last_sync_at is not None:
            age = _utc_now() - _as_aware_utc(state.last_sync_at)
            if age < timedelta(seconds=interval_seconds):
                return False

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    return True


def _run_guarded(
    lock: threading.Lock,
    state: IntegrationSyncState,
    action: Callable[[], T],
) -> T | None:
    with lock:
        if state.sync_running:
            return None
        state.sync_running = True
        state.last_error = None

    try:
        summary = action()
    except (RuntimeError, httpx.HTTPError) as exc:
        with lock:
            state.last_error = str(exc)
        raise
    except Exception as exc:
        with lock:
            state.last_error = str(exc)
        raise
    else:
        with lock:
            state.last_sync_at = _utc_now()
            state.last_error = None
        return summary
    finally:
        with lock:
            state.sync_running = False


def _sync_proxmox() -> ProxmoxSyncSummary:
    with SessionLocal() as db:
        try:
            return sync_proxmox_inventory(db)
        except Exception as exc:
            _notify_unreachable("pve", exc)
            raise


def _sync_pbs() -> PBSSyncSummary:
    with SessionLocal() as db:
        try:
            summary = sync_pbs_inventory(db)
        except Exception as exc:
            _notify_unreachable("pbs", exc)
            raise
        # Phase 6c: consistency of the source and rotation datastores.
        try:
            from app.services.datastore_health import check as check_datastores

            check_datastores(db)
        except Exception as exc:  # noqa: BLE001 - never fails the sync itself
            logger.warning("datastore health check failed: %s", exc)
        return summary


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _as_aware_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _notify_unreachable(target: str, exc: Exception) -> None:
    """PVE / PBS did not answer (or refused): one alert per 6 h (engine dedup).
    A connection that is simply not configured yet is not an alert."""
    text = str(exc)
    if "not configured" in text.lower():
        return
    from app.core.config import get_settings
    from app.services import notifications

    settings = get_settings()
    notifications.integration_unreachable(target, settings.pve_api_url if target == "pve" else settings.pbs_api_url)
