import logging
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response, status
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, SecretStr

from agent.direct_disk import missing_tools
from agent.main import (
    AgentSettings,
    build_command_failure_payload,
    check_source_datastore,
    current_timestamp,
    disk_usb_location_result,
    eject_dedicated_pbs_datastore_result,
    filesystem_usage_result,
    inspect_disk_result,
    log_source_datastore_state,
    prepare_disk_result,
    prepare_external_datastore_result,
    prepare_dedicated_pbs_datastore_result,
    cleanup_external_export_objects_result,
    cleanup_legacy_external_export_objects,
    external_export_objects_status,
    qemu_config_result,
    qemu_usb_attach_result,
    qemu_usb_detach_result,
    run_external_export_result,
    rescan_disks_result,
    spin_down_disk_result,
    usb_devices_result,
    version_payload,
)
from agent.pve_access import guest_addresses, provision_pve_access, vm_addresses


logger = logging.getLogger("agent.server")
SERVER_STARTED_AT = datetime.now(timezone.utc).isoformat()

# Result of the check that PBS_DATASTORE really exists on this PBS, run at
# startup and exposed in /health so the orchestrator can warn before a
# scheduled backup instead of failing at export time.
_source_datastore_state: dict[str, Any] | None = None


def refresh_source_datastore_state(settings: AgentSettings) -> dict[str, Any]:
    global _source_datastore_state
    _source_datastore_state = check_source_datastore(settings)
    log_source_datastore_state(_source_datastore_state)
    return _source_datastore_state


def current_source_datastore_state(settings: AgentSettings) -> dict[str, Any]:
    # Re-check only when there is no result yet or PBS could not be queried
    # (e.g. PBS services still starting when the agent booted). A missing
    # datastore stays reported until PBS_DATASTORE is fixed and the agent restarted.
    if _source_datastore_state is None or _source_datastore_state["status"] == "unavailable":
        return refresh_source_datastore_state(settings)
    return _source_datastore_state


AGENT_ROLES = ("host", "pbs")
_BOTH = frozenset(AGENT_ROLES)
_HOST = frozenset({"host"})
_PBS = frozenset({"pbs"})
# Which role serves each route (§F of docs/PUBLIC_RELEASE_AUDIT.md): a stolen
# PBS agent token can no longer drive `qm set` on the Proxmox host, and a host
# token can no longer format disks through the PBS export endpoints.
ROUTE_ROLES: dict[str, frozenset[str]] = {
    "/health": _BOTH,
    "/version": _BOTH,
    "/capabilities": _BOTH,
    # Used by the API through both clients (host: disk_preparation_agent, PBS: bridge).
    "/prepare-disk": _BOTH,
    "/qemu/usb/attach": _HOST,
    "/qemu/usb/detach": _HOST,
    "/qemu/config": _HOST,
    "/disk/spin-down": _HOST,
    "/disk/usb-location": _HOST,
    # Passthrough watch: is the disk handed to the PBS VM still plugged in?
    "/usb/devices": _HOST,
    # Disks page "Run detection again": sends a disk report now.
    "/disk/rescan": _HOST,
    # Setup wizard: pveum provisioning of pbo@pve!pbo, guest agent addresses.
    "/pve/provision-access": _HOST,
    "/pve/guest-addresses": _HOST,
    "/pve/vm-addresses": _HOST,
    "/prepare-external-datastore": _PBS,
    "/prepare-dedicated-pbs-datastore": _PBS,
    "/eject-dedicated-pbs-datastore": _PBS,
    "/inspect-disk": _PBS,
    "/filesystem-usage": _PBS,
    "/run-external-export": _PBS,
    "/cleanup-legacy-external-export-objects": _PBS,
    "/external-export-objects/status": _PBS,
    "/external-export-objects/cleanup": _PBS,
    # B41: stale (dead) mounts of a removable datastore path inside the PBS
    # VM, through its QEMU guest agent (`qm guest exec`).
    "/pbs-guest/agent": _HOST,
    "/pbs-guest/mounts/cleanup": _HOST,
    # Self-update pushed by the app (agent/self_update.py).
    # B49: ejected disk brought back without unplugging it (USB re-enumeration).
    "/disk/reactivate": _HOST,
    # Mode "direct": the backup disk stays on the Proxmox host (agent/direct_disk.py).
    "/direct-disk/state": _HOST,
    "/direct-disk/prepare": _HOST,
    "/direct-disk/mount": _HOST,
    "/direct-disk/unmount": _HOST,
    "/direct-disk/recovery-key": _HOST,
    "/direct-disk/clean-dump": _HOST,
    "/direct-disk/verify": _HOST,
    "/direct-disk/verify-cancel": _HOST,
    "/self-update": _BOTH,
    "/self-update/status": _BOTH,
}


def validate_role(role: str) -> None:
    if role and role not in AGENT_ROLES:
        raise RuntimeError(f"AGENT_ROLE must be one of {', '.join(AGENT_ROLES)} (or empty), got {role!r}.")


def route_allowed(path: str, role: str) -> bool:
    """Unknown routes are only served when no role is configured (fail closed)."""
    if not role:
        return True
    return role in ROUTE_ROLES.get(path, frozenset())


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings = get_settings()
    validate_role(settings.role)
    if not settings.role:
        logger.warning("AGENT_ROLE is not set: every agent route (host and PBS) is served. Set AGENT_ROLE=host or pbs.")
    refresh_source_datastore_state(settings)
    yield


app = FastAPI(title="Proxmox Backup Orchestrator Agent", version="0.1.0", lifespan=lifespan)

# Proxmox Backup Server datastore names: safe charset only, and never allowed to
# start with `-` so it can't be parsed as a CLI option by `proxmox-backup-manager`.
DATASTORE_NAME_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,62}$"
# QEMU USB host mapping: either "<busnum>-<port>[.<port>...]" or "<vendid>:<prodid>"
# hex pairs (see apps/api/app/services/disk_handoff.py:_qemu_usb_host_mapping).
QEMU_USB_HOST_PATTERN = r"^(?:[0-9]+-[0-9]+(?:\.[0-9]+)*|[0-9A-Fa-f]{4}:[0-9A-Fa-f]{4})$"


class PrepareDiskRequest(BaseModel):
    disk: str = Field(min_length=1)
    mode: str
    mount_base_path: str | None = Field(default=None, max_length=255)
    confirm_destructive: bool = False


class PrepareExternalDatastoreRequest(BaseModel):
    mount_path: str = Field(min_length=1)
    target_path: str = Field(min_length=1)
    mode: str
    callback_run_id: int | None = Field(default=None, gt=0)
    callback_url: str | None = Field(default=None, min_length=1)
    callback_token: str | None = Field(default=None, min_length=1)


class RunExternalExportRequest(BaseModel):
    target_path: str = Field(min_length=1)
    datastore_name: str = Field(pattern=DATASTORE_NAME_PATTERN)
    mode: str
    callback_run_id: int | None = Field(default=None, gt=0)
    callback_url: str | None = Field(default=None, min_length=1)
    callback_token: str | None = Field(default=None, min_length=1)
    target_datastore_name: str | None = Field(default=None, pattern=DATASTORE_NAME_PATTERN)
    persist_target_datastore: bool = False


class PrepareDedicatedPbsDatastoreRequest(BaseModel):
    disk: str = Field(min_length=1)
    datastore_name: str = Field(pattern=DATASTORE_NAME_PATTERN)
    confirmation: bool = False
    force_format: bool = False
    mount_path: str | None = Field(default=None, min_length=1)
    callback_run_id: int | None = Field(default=None, gt=0)
    callback_url: str | None = Field(default=None, min_length=1)
    callback_token: str | None = Field(default=None, min_length=1)


class EjectDedicatedPbsDatastoreRequest(BaseModel):
    serial: str = Field(min_length=1)
    datastore_name: str = Field(pattern=DATASTORE_NAME_PATTERN)
    mount_path: str = Field(min_length=1)
    callback_run_id: int | None = Field(default=None, gt=0)
    callback_url: str | None = Field(default=None, min_length=1)
    callback_token: str | None = Field(default=None, min_length=1)


class InspectDiskRequest(BaseModel):
    disk: str = Field(min_length=1)
    mount_base_path: str | None = Field(default=None, max_length=255)


class FilesystemUsageRequest(BaseModel):
    mount_path: str = Field(min_length=1)


class QemuUsbAttachRequest(BaseModel):
    vmid: int = Field(gt=0)
    slot: str = Field(pattern=r"^usb\d+$")
    host: str = Field(pattern=QEMU_USB_HOST_PATTERN)
    usb3: bool | None = None


class QemuUsbDetachRequest(BaseModel):
    vmid: int = Field(gt=0)
    slot: str = Field(pattern=r"^usb\d+$")


class QemuConfigRequest(BaseModel):
    vmid: int = Field(gt=0)


class GuestAddressesRequest(BaseModel):
    vmids: list[int] = Field(default_factory=list, max_length=64)


class DiskUsbLocationRequest(BaseModel):
    serial: str | None = Field(default=None, max_length=255)
    device: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9]{1,31}$")


class DiskReactivateRequest(BaseModel):
    serial: str = Field(min_length=1, max_length=255)
    port_id: str = Field(pattern=r"^\d+-\d+(?:\.\d+)*$", max_length=70)
    vendor_id: str | None = Field(default=None, pattern=r"^[0-9a-fA-F]{4}$")
    product_id: str | None = Field(default=None, pattern=r"^[0-9a-fA-F]{4}$")
    usb_serial: str | None = Field(default=None, max_length=255)


class VmAddressesRequest(BaseModel):
    vmid: int = Field(gt=0, le=999_999_999)


class SpinDownDiskRequest(BaseModel):
    disk: str = Field(min_length=1)


def get_settings() -> AgentSettings:
    return AgentSettings()


def require_agent_token(
    request: Request,
    x_agent_token: str | None = Header(default=None),
    settings: AgentSettings = Depends(get_settings),
) -> None:
    expected = settings.server_token
    if not expected:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="AGENT_SERVER_TOKEN is not configured on the host agent.",
        )
    if x_agent_token is None or not secrets.compare_digest(x_agent_token, expected):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid agent token.")
    # Role check after authentication, so unauthenticated callers learn nothing.
    route = request.scope.get("route")
    path = getattr(route, "path", None) or request.url.path
    if not route_allowed(path, settings.role):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"`{path}` is not served by this agent (AGENT_ROLE={settings.role}).",
        )


@app.get("/health")
def health(_: None = Depends(require_agent_token), settings: AgentSettings = Depends(get_settings)) -> dict[str, Any]:
    return {
        "ok": True,
        "hostname": settings.hostname,
        "agent_version": settings.agent_version,
        "observed_at": current_timestamp(),
        "server_started_at": SERVER_STARTED_AT,
        "source_datastore": current_source_datastore_state(settings),
    }


@app.get("/version")
def version(_: None = Depends(require_agent_token), settings: AgentSettings = Depends(get_settings)) -> dict[str, Any]:
    return {
        **version_payload(
            settings,
            [route.path for route in app.routes if route.path in ROUTE_ROLES and route_allowed(route.path, settings.role)],
        ),
        "role": settings.role or "all",
        "started_at": SERVER_STARTED_AT,
        # Mode "direct": the last check of the setup wizard.
        "missing_tools": [] if settings.role == "pbs" else missing_tools(),
    }


@app.get("/capabilities")
def capabilities(_: None = Depends(require_agent_token), settings: AgentSettings = Depends(get_settings)) -> dict[str, Any]:
    return version(_, settings)


@app.post("/prepare-disk", response_model=None)
def prepare_disk(
    payload: PrepareDiskRequest,
    _: None = Depends(require_agent_token),
) -> Response:
    return _run_endpoint(
        "prepare-disk",
        lambda: prepare_disk_result(
            payload.disk,
            payload.mode,
            payload.mount_base_path,
            payload.confirm_destructive,
        ),
    )


@app.post("/prepare-external-datastore", response_model=None)
def prepare_external_datastore(
    payload: PrepareExternalDatastoreRequest,
    _: None = Depends(require_agent_token),
    settings: AgentSettings = Depends(get_settings),
) -> Response:
    return _run_endpoint(
        "prepare-external-datastore",
        lambda: prepare_external_datastore_result(
            payload.mount_path,
            payload.target_path,
            payload.mode,
            settings,
            callback_run_id=payload.callback_run_id,
            callback_url=payload.callback_url,
            callback_token=payload.callback_token,
        ),
    )


@app.post("/prepare-dedicated-pbs-datastore", response_model=None)
def prepare_dedicated_pbs_datastore(
    payload: PrepareDedicatedPbsDatastoreRequest,
    _: None = Depends(require_agent_token),
    settings: AgentSettings = Depends(get_settings),
) -> Response:
    return _run_endpoint(
        "prepare-dedicated-pbs-datastore",
        lambda: prepare_dedicated_pbs_datastore_result(
            payload.disk,
            payload.datastore_name,
            payload.confirmation,
            payload.force_format,
            settings,
            preferred_mount_path=payload.mount_path,
            callback_run_id=payload.callback_run_id,
            callback_url=payload.callback_url,
            callback_token=payload.callback_token,
        ),
    )


@app.post("/eject-dedicated-pbs-datastore", response_model=None)
def eject_dedicated_pbs_datastore(
    payload: EjectDedicatedPbsDatastoreRequest,
    _: None = Depends(require_agent_token),
    settings: AgentSettings = Depends(get_settings),
) -> Response:
    return _run_endpoint(
        "eject-dedicated-pbs-datastore",
        lambda: eject_dedicated_pbs_datastore_result(
            payload.serial,
            payload.datastore_name,
            payload.mount_path,
            settings,
            callback_run_id=payload.callback_run_id,
            callback_url=payload.callback_url,
            callback_token=payload.callback_token,
        ),
    )


@app.post("/inspect-disk", response_model=None)
def inspect_disk(
    payload: InspectDiskRequest,
    _: None = Depends(require_agent_token),
) -> Response:
    return _run_endpoint(
        "inspect-disk",
        lambda: inspect_disk_result(payload.disk, payload.mount_base_path),
    )


@app.post("/filesystem-usage", response_model=None)
def filesystem_usage(
    payload: FilesystemUsageRequest,
    _: None = Depends(require_agent_token),
) -> Response:
    return _run_endpoint(
        "filesystem-usage",
        lambda: filesystem_usage_result(payload.mount_path),
    )


@app.post("/qemu/usb/attach", response_model=None)
def qemu_usb_attach(
    payload: QemuUsbAttachRequest,
    _: None = Depends(require_agent_token),
) -> Response:
    return _run_endpoint(
        "qemu-usb-attach",
        lambda: qemu_usb_attach_result(payload.vmid, payload.slot, payload.host, payload.usb3),
    )


@app.post("/qemu/usb/detach", response_model=None)
def qemu_usb_detach(
    payload: QemuUsbDetachRequest,
    _: None = Depends(require_agent_token),
) -> Response:
    return _run_endpoint(
        "qemu-usb-detach",
        lambda: qemu_usb_detach_result(payload.vmid, payload.slot),
    )


@app.post("/disk/spin-down", response_model=None)
def spin_down_disk(
    payload: SpinDownDiskRequest,
    _: None = Depends(require_agent_token),
) -> Response:
    return _run_endpoint(
        "disk-spin-down",
        lambda: spin_down_disk_result(payload.disk),
    )


@app.post("/disk/rescan", response_model=None)
def rescan_disks(
    _: None = Depends(require_agent_token),
    settings: AgentSettings = Depends(get_settings),
) -> Response:
    return _run_endpoint("disk-rescan", lambda: rescan_disks_result(settings))


@app.post("/qemu/config", response_model=None)
def qemu_config(
    payload: QemuConfigRequest,
    _: None = Depends(require_agent_token),
) -> Response:
    return _run_endpoint(
        "qemu-config",
        lambda: qemu_config_result(payload.vmid),
    )


@app.post("/run-external-export", response_model=None)
def run_external_export(
    payload: RunExternalExportRequest,
    _: None = Depends(require_agent_token),
    settings: AgentSettings = Depends(get_settings),
) -> Response:
    return _run_endpoint(
        "run-external-export",
        lambda: run_external_export_result(
            payload.target_path,
            payload.datastore_name,
            payload.mode,
            settings,
            callback_run_id=payload.callback_run_id,
            callback_url=payload.callback_url,
            callback_token=payload.callback_token,
            target_datastore_name=payload.target_datastore_name,
            persist_target_datastore=payload.persist_target_datastore,
        ),
    )


@app.post("/cleanup-legacy-external-export-objects", response_model=None)
def cleanup_legacy_external_export(
    _: None = Depends(require_agent_token),
    settings: AgentSettings = Depends(get_settings),
) -> Response:
    return _run_endpoint(
        "cleanup-legacy-external-export-objects",
        lambda: cleanup_legacy_external_export_objects(settings),
    )


@app.post("/external-export-objects/status", response_model=None)
def external_export_status(
    _: None = Depends(require_agent_token),
    settings: AgentSettings = Depends(get_settings),
) -> Response:
    return _run_endpoint("external-export-objects-status", lambda: external_export_objects_status(settings))


@app.post("/external-export-objects/cleanup", response_model=None)
def cleanup_external_export_objects(
    _: None = Depends(require_agent_token),
    settings: AgentSettings = Depends(get_settings),
) -> Response:
    return _run_endpoint("external-export-objects-cleanup", lambda: cleanup_external_export_objects_result(settings))


@app.post("/pve/provision-access", response_model=None)
def pve_provision_access(
    _: None = Depends(require_agent_token),
    settings: AgentSettings = Depends(get_settings),
) -> Response:
    # The response carries the new token secret: never log it (errors only).
    return _run_endpoint("pve-provision-access", lambda: provision_pve_access(settings.server_host))


@app.post("/pve/guest-addresses", response_model=None)
def pve_guest_addresses(
    payload: GuestAddressesRequest,
    _: None = Depends(require_agent_token),
) -> Response:
    return _run_endpoint("pve-guest-addresses", lambda: guest_addresses(payload.vmids))


class PbsGuestRequest(BaseModel):
    vmid: int = Field(gt=0)
    path: str | None = Field(default=None, max_length=255)


@app.post("/pbs-guest/agent", response_model=None)
def pbs_guest_agent(payload: PbsGuestRequest, _: None = Depends(require_agent_token)) -> Response:
    from agent.mounts import guest_agent_status

    return _run_endpoint("pbs-guest-agent", lambda: guest_agent_status(payload.vmid))


@app.post("/pbs-guest/mounts/cleanup", response_model=None)
def pbs_guest_mounts_cleanup(payload: PbsGuestRequest, _: None = Depends(require_agent_token)) -> Response:
    from agent.mounts import cleanup_dead_mounts

    return _run_endpoint("pbs-guest-mounts-cleanup", lambda: cleanup_dead_mounts(payload.vmid, payload.path or ""))


@app.get("/usb/devices", response_model=None)
def usb_devices(_: None = Depends(require_agent_token)) -> Response:
    return _run_endpoint("usb-devices", usb_devices_result)


@app.post("/disk/usb-location", response_model=None)
def disk_usb_location(
    payload: DiskUsbLocationRequest,
    _: None = Depends(require_agent_token),
) -> Response:
    return _run_endpoint("disk-usb-location", lambda: disk_usb_location_result(payload.serial, payload.device))


@app.post("/disk/reactivate", response_model=None)
def disk_reactivate(
    payload: DiskReactivateRequest,
    _: None = Depends(require_agent_token),
    settings: AgentSettings = Depends(get_settings),
) -> Response:
    from agent.main import disk_reactivate_result

    expected = {"vendor_id": payload.vendor_id, "product_id": payload.product_id, "usb_serial": payload.usb_serial}
    return _run_endpoint("disk-reactivate", lambda: disk_reactivate_result(settings, payload.serial, payload.port_id, expected))


@app.post("/pve/vm-addresses", response_model=None)
def pve_vm_addresses(
    payload: VmAddressesRequest,
    _: None = Depends(require_agent_token),
) -> Response:
    return _run_endpoint("pve-vm-addresses", lambda: vm_addresses(payload.vmid))


class SelfUpdateRequest(BaseModel):
    build_id: str = Field(min_length=12, max_length=64, pattern=r"^[0-9a-f]+$")
    sha256: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-fA-F]+$")


@app.post("/self-update", response_model=None)
def self_update_start(
    payload: SelfUpdateRequest,
    _: None = Depends(require_agent_token),
    settings: AgentSettings = Depends(get_settings),
) -> Response:
    """Only the expected build and archive SHA-256 come from the request: the
    archive is always fetched from this agent's own app, pinned."""
    from agent.self_update import SelfUpdateError, start_update

    try:
        return JSONResponse(content=start_update(settings, payload.build_id, payload.sha256.lower()))
    except SelfUpdateError as exc:
        code = 409 if exc.code in {"update_in_progress", "not_registered"} else 422
        return JSONResponse(status_code=code, content={"ok": False, "error_code": exc.code, "message": str(exc)})
    except Exception as exc:  # noqa: BLE001
        logger.exception("Agent self-update failed")
        return JSONResponse(status_code=500, content=build_command_failure_payload("self-update", exc))


@app.get("/self-update/status")
def self_update_status(_: None = Depends(require_agent_token), settings: AgentSettings = Depends(get_settings)) -> dict[str, Any]:
    from agent.main import agent_build_id
    from agent.self_update import read_state

    return {"ok": True, "build_id": agent_build_id(settings), "update": read_state()}


# --- Mode "direct": the backup disk stays on the Proxmox host -----------------------

UUID_PATTERN = r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"


class DirectVolume(BaseModel):
    partuuid: str = Field(pattern=UUID_PATTERN)
    fs_uuid: str = Field(pattern=UUID_PATTERN)
    luks_uuid: str | None = Field(default=None, pattern=UUID_PATTERN)


class DirectStateRequest(BaseModel):
    serial: str = Field(min_length=1, max_length=255)
    volume: DirectVolume | None = None
    describe: bool = False


class DirectMountRequest(BaseModel):
    serial: str = Field(min_length=1, max_length=255)
    volume: DirectVolume
    key: SecretStr | None = Field(default=None, min_length=32, max_length=128)


class DirectPrepareRequest(DirectMountRequest):
    recovery_key: SecretStr | None = Field(default=None, min_length=32, max_length=128)
    # `content_id` of what the operator agreed to erase (GET it from the state).
    erase: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class DirectUnmountRequest(BaseModel):
    serial: str = Field(min_length=1, max_length=255)
    spin_down: bool = False


class DirectRecoveryKeyRequest(BaseModel):
    serial: str = Field(min_length=1, max_length=255)
    volume: DirectVolume
    key: SecretStr = Field(min_length=32, max_length=128)
    recovery_key: SecretStr = Field(min_length=32, max_length=128)


class DirectCleanDumpRequest(BaseModel):
    serial: str = Field(min_length=1, max_length=255)
    volume: DirectVolume
    # The vzdump task, and the exact names it may have left (agent/dump_files.py checks them).
    upid: str = Field(min_length=1, max_length=255)
    names: list[Annotated[str, Field(max_length=100)]] = Field(min_length=1, max_length=12)


class DirectVerifyRequest(BaseModel):
    serial: str = Field(min_length=1, max_length=255)
    volume: DirectVolume
    # Chosen by the app: the same request again gives the progress.
    job: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=100)
    sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class DirectVerifyCancelRequest(BaseModel):
    job: str = Field(min_length=1, max_length=64)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError) -> Response:
    if not request.url.path.startswith("/direct-disk/"):
        return await request_validation_exception_handler(request, exc)
    # The default answer repeats the rejected body, which may hold a disk key.
    fields = [{"loc": list(error["loc"]), "type": error["type"]} for error in exc.errors()]
    return JSONResponse(status_code=422, content={"ok": False, "error_code": "invalid_request", "message": "Invalid request.", "detail": fields})


def _volume(value: DirectVolume | None):
    from agent.direct_disk import Volume

    return Volume(value.partuuid, value.fs_uuid, value.luks_uuid) if value else None


def _secret(value: SecretStr | None) -> str | None:
    return value.get_secret_value() if value else None


def _run_direct(name: str, action) -> Response:
    """409 + a stable code for a refusal; an unexpected error only gives its
    type, since nobody checked that its text is safe to show."""
    from agent.direct_disk import DirectDiskError

    try:
        return JSONResponse(content=action())
    except DirectDiskError as exc:
        logger.warning("Agent HTTP command %s refused (%s): %s", name, exc.error_code, exc)
        content = {"ok": False, "error_code": exc.error_code, "message": str(exc), "params": exc.params}
        return JSONResponse(status_code=409, content=content)
    except Exception as exc:  # noqa: BLE001
        logger.error("Agent HTTP command %s failed (%s)", name, type(exc).__name__)
        content = {"ok": False, "error_code": "unexpected", "message": f"Unexpected error ({type(exc).__name__}).", "params": {}}
        return JSONResponse(status_code=500, content=content)


def _direct():
    from agent.direct_disk import disks

    return disks


@app.post("/direct-disk/state", response_model=None)
def direct_disk_state(payload: DirectStateRequest, _: None = Depends(require_agent_token)) -> Response:
    return _run_direct("direct-disk-state", lambda: _direct().state(payload.serial, _volume(payload.volume), describe=payload.describe))


@app.post("/direct-disk/prepare", response_model=None)
def direct_disk_prepare(payload: DirectPrepareRequest, _: None = Depends(require_agent_token)) -> Response:
    return _run_direct(
        "direct-disk-prepare",
        lambda: _direct().prepare(
            payload.serial,
            _volume(payload.volume),
            key=_secret(payload.key),
            recovery_key=_secret(payload.recovery_key),
            erase=payload.erase,
        ),
    )


@app.post("/direct-disk/mount", response_model=None)
def direct_disk_mount(payload: DirectMountRequest, _: None = Depends(require_agent_token)) -> Response:
    return _run_direct("direct-disk-mount", lambda: _direct().mount(payload.serial, _volume(payload.volume), key=_secret(payload.key)))


@app.post("/direct-disk/unmount", response_model=None)
def direct_disk_unmount(payload: DirectUnmountRequest, _: None = Depends(require_agent_token)) -> Response:
    return _run_direct("direct-disk-unmount", lambda: _direct().unmount(payload.serial, spin_down=payload.spin_down))


@app.post("/direct-disk/recovery-key", response_model=None)
def direct_disk_recovery_key(payload: DirectRecoveryKeyRequest, _: None = Depends(require_agent_token)) -> Response:
    return _run_direct(
        "direct-disk-recovery-key",
        lambda: _direct().replace_recovery_key(
            payload.serial,
            _volume(payload.volume),
            key=payload.key.get_secret_value(),
            recovery_key=payload.recovery_key.get_secret_value(),
        ),
    )


@app.post("/direct-disk/clean-dump", response_model=None)
def direct_disk_clean_dump(payload: DirectCleanDumpRequest, _: None = Depends(require_agent_token)) -> Response:
    volume = _volume(payload.volume)
    return _run_direct("direct-disk-clean-dump", lambda: _direct().clean_dump(payload.serial, volume, upid=payload.upid, names=payload.names))


@app.post("/direct-disk/verify", response_model=None)
def direct_disk_verify(payload: DirectVerifyRequest, _: None = Depends(require_agent_token)) -> Response:
    volume = _volume(payload.volume)
    return _run_direct(
        "direct-disk-verify", lambda: _direct().verify(payload.serial, volume, job=payload.job, name=payload.name, sha256=payload.sha256)
    )


@app.post("/direct-disk/verify-cancel", response_model=None)
def direct_disk_verify_cancel(payload: DirectVerifyCancelRequest, _: None = Depends(require_agent_token)) -> Response:
    return _run_direct("direct-disk-verify-cancel", lambda: _direct().cancel_verify(payload.job))


def _run_endpoint(command_name: str, action) -> Response:
    try:
        return JSONResponse(content=action())
    except Exception as exc:
        logger.exception("Agent HTTP command %s failed", command_name)
        return JSONResponse(status_code=500, content=build_command_failure_payload(command_name, exc))
