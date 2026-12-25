from collections.abc import Mapping
from typing import Any
from urllib.parse import quote, urlencode

import httpx

from app.core.config import Settings, get_settings
from app.core.tls import build_tls_verify


# Fields the Proxmox API includes on GET /cluster/backup/{id} but rejects as
# unknown/read-only on PUT ("property is not defined in schema and the schema
# does not allow additional properties"). update_backup_job_selection() round
# trips every other field from GET into PUT, so this list must be kept
# up to date if Proxmox ever adds another read-only field to that response —
# if that happens again, `_describe_pve_error()` will name the exact field to
# add here, the same way it identified `type` here.
BACKUP_JOB_READ_ONLY_FIELDS = {"id", "digest", "next-run", "next_run", "type"}


def _describe_pve_error(response: httpx.Response) -> str:
    """Build a diagnostic message from a failed Proxmox API response.

    `response.raise_for_status()` alone only reports the HTTP status line
    (e.g. "400 Parameter verification failed") — Proxmox puts the actually
    useful detail (which parameter, and why) in the JSON body's `errors`
    dict, which was previously discarded. Surfacing it here means a bad
    request is self-diagnosing from the app's error message instead of
    requiring an SSH session to read the API's own logs.
    """
    prefix = f"HTTP {response.status_code} for {response.request.method} {response.request.url.path}"
    try:
        body = response.json()
    except ValueError:
        text = response.text.strip()
        return f"{prefix}: {text[:500]}" if text else prefix

    parts = []
    message = body.get("message")
    if message:
        parts.append(str(message))
    errors = body.get("errors")
    if isinstance(errors, dict) and errors:
        parts.append("; ".join(f"{field}: {reason}" for field, reason in errors.items()))
    if not parts:
        return prefix
    return f"{prefix}: {' — '.join(parts)}"


def _complete_list(data: Any) -> list[dict]:
    """What is not on this list is taken as gone: anything else than a list is
    an error, never "nothing"."""
    if not isinstance(data, list):
        raise RuntimeError("Proxmox gave an incomplete answer")
    return data


class ProxmoxClient:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    @property
    def headers(self) -> Mapping[str, str]:
        return {
            "Authorization": (
                f"PVEAPIToken={self.settings.pve_api_token_id}="
                f"{self.settings.pve_api_token_secret}"
            )
        }

    def _request(self, method: str, path: str, *, data: Mapping[str, Any] | None = None) -> Any:
        if not self.settings.pve_api_token_id or not self.settings.pve_api_token_secret:
            raise RuntimeError("Proxmox API token credentials are not configured")

        with httpx.Client(
            base_url=self.settings.pve_api_url.rstrip("/") + "/",
            headers=self.headers,
            verify=build_tls_verify(self.settings.pve_verify_ssl, self.settings.pve_fingerprint),
            timeout=20.0,
        ) as client:
            response = client.request(method, path.lstrip("/"), data=data)
            if response.is_error:
                raise RuntimeError(_describe_pve_error(response))
            payload = response.json()

        return payload.get("data", payload)

    def _get(self, path: str) -> Any:
        return self._request("GET", path)

    def _post(self, path: str, *, data: Mapping[str, Any] | None = None) -> Any:
        return self._request("POST", path, data=data)

    def _put(self, path: str, *, data: Mapping[str, Any] | None = None) -> Any:
        return self._request("PUT", path, data=data)

    def _delete(self, path: str) -> Any:
        return self._request("DELETE", path)

    def get_cluster_status(self) -> list[dict]:
        data = self._get("cluster/status")
        return data if isinstance(data, list) else [data]

    def list_qemu_vms(self, node_name: str) -> list[dict]:
        return _complete_list(self._get(f"nodes/{node_name}/qemu"))

    def list_lxc_containers(self, node_name: str) -> list[dict]:
        return _complete_list(self._get(f"nodes/{node_name}/lxc"))

    def list_usb_devices(self, node_name: str) -> list[dict]:
        data = self._get(f"nodes/{node_name}/hardware/usb")
        return data if isinstance(data, list) else []

    def list_backup_jobs(self) -> list[dict]:
        data = self._get("cluster/backup")
        return data if isinstance(data, list) else []

    def get_backup_job(self, job_id: str) -> dict:
        data = self._get(f"cluster/backup/{quote(job_id, safe='')}")
        return data if isinstance(data, dict) else {}

    def update_backup_job_selection(self, job_id: str, selected_vmids: list[int]) -> Any:
        current = self.get_backup_job(job_id)
        if not current:
            raise RuntimeError(f"Proxmox backup job `{job_id}` was not found")
        if not is_include_selected_backup_job(current):
            raise RuntimeError("Backup job selection mode is not supported for modification in PBO")

        data = {
            key: flatten_pve_property_value(value)
            for key, value in current.items()
            if key not in BACKUP_JOB_READ_ONLY_FIELDS
        }
        data["vmid"] = ",".join(str(vmid) for vmid in sorted(set(selected_vmids)))
        data["all"] = 0
        return self._put(f"cluster/backup/{quote(job_id, safe='')}", data=data)

    def create_backup_job(self, data: Mapping[str, Any]) -> Any:
        return self._post("cluster/backup", data=data)

    def replace_backup_job(self, job_id: str, data: Mapping[str, Any]) -> Any:
        return self._put(f"cluster/backup/{quote(job_id, safe='')}", data=data)

    def delete_backup_job(self, job_id: str) -> Any:
        return self._delete(f"cluster/backup/{quote(job_id, safe='')}")

    def list_storages(self) -> list[dict]:
        data = self._get("storage")
        return data if isinstance(data, list) else []

    def create_storage(self, data: Mapping[str, Any]) -> Any:
        return self._post("storage", data=data)

    def update_storage(self, storage_id: str, data: Mapping[str, Any]) -> Any:
        return self._put(f"storage/{quote(storage_id, safe='')}", data=data)

    # --- backups to a disk kept on the host (BACKUP_MODE=direct) ---------------------

    def start_vzdump(self, node: str, data: Mapping[str, Any]) -> Any:
        return self._post(f"nodes/{quote(node, safe='')}/vzdump", data=data)

    def task_status(self, node: str, upid: str) -> dict:
        data = self._get(f"nodes/{quote(node, safe='')}/tasks/{quote(upid, safe='')}/status")
        return data if isinstance(data, dict) else {}

    def task_log(self, node: str, upid: str, start: int, limit: int) -> list[dict]:
        data = self._get(f"nodes/{quote(node, safe='')}/tasks/{quote(upid, safe='')}/log?start={int(start)}&limit={int(limit)}")
        return data if isinstance(data, list) else []

    def stop_task(self, node: str, upid: str) -> Any:
        return self._delete(f"nodes/{quote(node, safe='')}/tasks/{quote(upid, safe='')}")

    def list_tasks(self, node: str, **filters: Any) -> list[dict]:
        data = self._get(f"nodes/{quote(node, safe='')}/tasks?{urlencode(filters)}")
        return data if isinstance(data, list) else []

    def guest_config(self, node: str, kind: str, vmid: str) -> dict:
        """`kind`: "qemu" | "lxc"."""
        data = self._get(f"nodes/{quote(node, safe='')}/{kind}/{quote(vmid, safe='')}/config")
        return data if isinstance(data, dict) else {}

    def storage_status(self, node: str, storage_id: str) -> dict:
        data = self._get(f"nodes/{quote(node, safe='')}/storage/{quote(storage_id, safe='')}/status")
        return data if isinstance(data, dict) else {}

    def list_backups(self, node: str, storage_id: str) -> list[dict]:
        return _complete_list(self._get(f"nodes/{quote(node, safe='')}/storage/{quote(storage_id, safe='')}/content?content=backup"))

    def delete_volume(self, node: str, storage_id: str, volume: str) -> Any:
        """One exact volume; the UPID of the task."""
        return self._delete(f"nodes/{quote(node, safe='')}/storage/{quote(storage_id, safe='')}/content/{quote(volume, safe='')}")

    # --- restores (services/direct_restore.py) ----------------------------------------

    def cluster_guests(self) -> list[dict]:
        """Every VM and container of the cluster: vmid, type, node, name, status."""
        return _complete_list(self._get("cluster/resources?type=vm"))

    def next_vmid(self) -> str:
        return str(self._get("cluster/nextid"))

    def is_vmid_free(self, vmid: str) -> bool:
        """Asked to Proxmox: it also knows the machines the token cannot see."""
        try:
            self._get(f"cluster/nextid?{urlencode({'vmid': vmid})}")
        except RuntimeError as exc:
            if str(exc).startswith("HTTP 400"):
                return False
            raise
        return True

    def permissions(self, path: str) -> dict:
        """Effective privileges of the token on this path."""
        data = self._get(f"access/permissions?{urlencode({'path': path})}")
        return (data.get(path) or {}) if isinstance(data, dict) else {}

    def backup_config(self, node: str, volume: str) -> str:
        """The configuration of the machine, as it is inside a backup."""
        return str(self._get(f"nodes/{quote(node, safe='')}/vzdump/extractconfig?{urlencode({'volume': volume})}") or "")

    def guest_current_config(self, node: str, kind: str, vmid: str) -> dict:
        """Without the changes that wait for the next start (`guest_config` has them)."""
        data = self._get(f"nodes/{quote(node, safe='')}/{kind}/{quote(vmid, safe='')}/config?current=1")
        return data if isinstance(data, dict) else {}

    def guest_status(self, node: str, kind: str, vmid: str) -> dict:
        data = self._get(f"nodes/{quote(node, safe='')}/{kind}/{quote(vmid, safe='')}/status/current")
        return data if isinstance(data, dict) else {}

    def guest_snapshots(self, node: str, kind: str, vmid: str) -> list[str]:
        data = _complete_list(self._get(f"nodes/{quote(node, safe='')}/{kind}/{quote(vmid, safe='')}/snapshot"))
        return [str(item.get("name")) for item in data if item.get("name") != "current"]

    def snapshot_config(self, node: str, kind: str, vmid: str, name: str) -> dict:
        data = self._get(f"nodes/{quote(node, safe='')}/{kind}/{quote(vmid, safe='')}/snapshot/{quote(name, safe='')}/config")
        return data if isinstance(data, dict) else {}

    def node_storages(self, node: str, content: str) -> list[dict]:
        """The enabled storages of this node for `content`, with their room."""
        return _complete_list(self._get(f"nodes/{quote(node, safe='')}/storage?{urlencode({'content': content, 'enabled': 1})}"))

    def guest_volumes(self, node: str, storage_id: str, vmid: str) -> list[str]:
        """The disks this number owns on a storage, used or not."""
        path = f"nodes/{quote(node, safe='')}/storage/{quote(storage_id, safe='')}/content?{urlencode({'vmid': vmid})}"
        return [str(item["volid"]) for item in _complete_list(self._get(path)) if item.get("content") in {"images", "rootdir"}]

    def restore_guest(self, node: str, kind: str, data: Mapping[str, Any]) -> Any:
        """`kind`: "qemu" | "lxc"; the UPID of the task."""
        return self._post(f"nodes/{quote(node, safe='')}/{kind}", data=data)

    def delete_guest(self, node: str, kind: str, vmid: str) -> Any:
        """A stopped machine and the disks of its configuration; the UPID."""
        return self._delete(f"nodes/{quote(node, safe='')}/{kind}/{quote(vmid, safe='')}")

    def node_time(self, node: str) -> dict:
        data = self._get(f"nodes/{quote(node, safe='')}/time")
        return data if isinstance(data, dict) else {}

    def node_status(self, node: str) -> dict:
        data = self._get(f"nodes/{quote(node, safe='')}/status")
        return data if isinstance(data, dict) else {}


def flatten_pve_property_value(value: Any) -> Any:
    """Re-flatten a PVE "property string" field back to its `key=value,...`
    wire format.

    The Proxmox API returns most property-string fields (notably
    `prune-backups`) as a plain string when they have a single component, but
    expands them into a JSON object when they have more than one (e.g.
    `{"keep-last": "4", "keep-monthly": "8"}`). That object form is only ever
    valid for reading — sending it back verbatim in a PUT/POST body (as
    `update_backup_job_selection` does, by round-tripping every field from a
    GET) makes the Proxmox API reject the whole request with a generic
    `400 Parameter verification failed`, since it doesn't understand a form
    field whose value is a nested object. Keys are sorted for a stable,
    deterministic order.
    """
    if isinstance(value, dict):
        return ",".join(f"{key}={value[key]}" for key in sorted(value))
    return value


def parse_backup_job_vmids(job: Mapping[str, Any]) -> list[int]:
    value = job.get("vmid")
    if value is None:
        return []
    if isinstance(value, (int, float)):
        return [int(value)]
    if isinstance(value, list):
        result: list[int] = []
        for item in value:
            try:
                result.append(int(item))
            except (TypeError, ValueError):
                continue
        return sorted(set(result))
    if isinstance(value, str):
        result = []
        for part in value.replace(";", ",").split(","):
            part = part.strip()
            if not part:
                continue
            try:
                result.append(int(part))
            except ValueError:
                continue
        return sorted(set(result))
    return []


def is_include_selected_backup_job(job: Mapping[str, Any]) -> bool:
    if str(job.get("all", "0")).lower() in {"1", "true", "yes"}:
        return False
    if job.get("pool") or job.get("exclude"):
        return False
    return bool(parse_backup_job_vmids(job))
