"""Checks before the end of the first-run wizard: one list, read now, with only
what the backup mode needs. Nothing is written anywhere.

Each item: `key`, `status` (ok | failed | skipped), and when it is not
ok, a stable `code` translated by the UI, `params` for its sentence and
`commands` ({"where": "host" | "pbs", "command": …}) to run as they are.
Only "ok" everywhere ends the wizard; "skipped" = could not be read because of another
item, which is the one to look at.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from app.core.config import Settings
from app.services.engines import get_engine
from app.services.pbs_provisioning import PBS_MIN_VERSION, parse_version

PVE_MIN_MAJOR = 8
# A restarted PBO finds a task again by its start time, 5 s around its own clock
# (services/direct_backup.py `find_task`, services/guest_restores.py).
CLOCK_MARGIN_SECONDS = 5
AGENT_TIMEOUT_SECONDS = 15.0

# Where Proxmox checks each privilege of the role PBO (docs/PERMISSIONS.md).
_PRIVILEGE_PATHS = {"Sys": "/", "VM": "/vms", "Datastore": "/storage", "SDN": "/sdn/zones"}

Item = dict[str, Any]


def _ok(key: str, **params: Any) -> Item:
    return {"key": key, "status": "ok", "code": None, "params": params, "commands": []}


def _failed(key: str, code: str, commands: list[dict[str, str]] | None = None, *, status: str = "failed", **params: Any) -> Item:
    return {"key": key, "status": status, "code": code, "params": params, "commands": commands or []}


def _skipped(key: str) -> Item:
    return _failed(key, "not_read", status="skipped")


def _on(where: str, *commands: str) -> list[dict[str, str]]:
    return [{"where": where, "command": command} for command in commands]


# --- Proxmox VE -------------------------------------------------------------------


def _proxmox(settings: Settings) -> list[Item]:
    from app.services.proxmox_client import ProxmoxClient

    client = ProxmoxClient(settings)
    try:
        version = str((client._get("version") or {}).get("version") or "")
    except Exception as exc:  # noqa: BLE001 - shown as "does not answer", with the detail
        return [_failed("pve", "pve_unreachable", detail=str(exc)[:300]), _skipped("pve_rights"), _skipped("clock")]
    supported = parse_version(version)[0] >= PVE_MIN_MAJOR
    answers = _ok("pve", version=version) if supported else _failed("pve", "pve_too_old", version=version or "?", minimum=PVE_MIN_MAJOR)
    return [answers, _pve_rights(client), _clock(client, settings.pve_node_name)]


def _pve_rights(client: Any) -> Item:
    from app.services.pve_job_runs import role_command
    from app.services.setup_wizard import PVE_PRIVILEGES

    try:
        held = {path: client.permissions(path) for path in _PRIVILEGE_PATHS.values()}
    except Exception as exc:  # noqa: BLE001
        return _failed("pve_rights", "rights_not_read", detail=str(exc)[:300])
    missing = [name for name in PVE_PRIVILEGES if name not in held[_PRIVILEGE_PATHS[name.split(".")[0]]]]
    if missing:
        return _failed("pve_rights", "pve_rights_missing", _on("host", role_command()), privileges=", ".join(missing))
    return _ok("pve_rights")


def _clock(client: Any, node: str) -> Item:
    try:
        before = time.time()
        host = float(client.node_time(node)["time"])  # whole seconds
        after = time.time()
    except Exception as exc:  # noqa: BLE001
        return _failed("clock", "clock_not_read", detail=str(exc)[:300])
    # Anywhere between the request and its answer, the clocks agree.
    drift = max(before - host - 1, host - after, 0)
    if drift > CLOCK_MARGIN_SECONDS:
        return _failed("clock", "clock_differs", _on("host", "timedatectl"), seconds=round(drift))
    return _ok("clock")


# --- host agent -------------------------------------------------------------------


def _agent(settings: Settings, direct: bool) -> list[Item]:
    from app.services.agent_bootstrap import shipped_agent
    from app.services.host_agent import HostAgentClient

    tools = ["host_tools"] if direct else []
    if not settings.host_agent_base_url or not settings.host_agent_token:
        return [_failed("agent", "agent_missing"), *map(_skipped, ["agent_version", *tools])]
    client = HostAgentClient(
        base_url=settings.host_agent_base_url,
        token=settings.host_agent_token,
        timeout_seconds=AGENT_TIMEOUT_SECONDS,
        label="Host agent",
        fingerprint=settings.host_agent_fingerprint,
    )
    try:
        found = client.get_version()
    except Exception as exc:  # noqa: BLE001
        code = "agent_refused" if getattr(exc, "status_code", None) in (401, 403) else "agent_unreachable"
        return [_failed("agent", code, detail=str(exc)[:300]), *map(_skipped, ["agent_version", *tools])]
    shipped = shipped_agent()
    version = str(found.get("agent_version") or "?")
    current = shipped is None or found.get("build_id") == shipped["build_id"]
    items = [_ok("agent"), _ok("agent_version", version=version) if current else _failed("agent_version", "agent_outdated", version=version)]
    if direct:
        items.append(_host_tools(found.get("missing_tools")))
    return items


def _host_tools(missing: Any) -> Item:
    if missing is None:
        return _skipped("host_tools")  # an older agent: "agent_version" says it
    if not missing:
        return _ok("host_tools")
    packages = " ".join(sorted({str(item["package"]) for item in missing}))
    return _failed("host_tools", "tools_missing", _on("host", f"apt-get install {packages}"), tools=", ".join(str(item["tool"]) for item in missing))


# --- PBS --------------------------------------------------------------------------


def _pbs(settings: Settings) -> list[Item]:
    from app.services import pbs_permissions
    from app.services.pbs_client import PBSClient

    client = PBSClient(settings)
    try:
        version = str(client.get_version().get("version") or "")
    except Exception as exc:  # noqa: BLE001
        return [_failed("pbs", "pbs_unreachable", detail=str(exc)[:300]), _skipped("pbs_rights")]
    if settings.pbs_mode != "api":  # legacy PBS agent: it needs neither
        return [_ok("pbs", version=version)]
    recent = parse_version(version) >= PBS_MIN_VERSION
    answers = _ok("pbs", version=version) if recent else _failed("pbs", "pbs_too_old", version=version or "?", minimum="3.3")
    missing = pbs_permissions.missing_privileges(client)
    if missing is None:
        return [answers, _failed("pbs_rights", "rights_not_read")]
    if missing:
        names = ", ".join(f"{name} ({path})" for path, lacking in missing.items() for name in lacking)
        commands = pbs_permissions.fix_command(settings.pbs_token_id, missing).split(" && ")
        return [answers, _failed("pbs_rights", "pbs_rights_missing", _on("pbs", *commands), privileges=names)]
    return [answers, _ok("pbs_rights")]


# --- the list ---------------------------------------------------------------------

ORDER = ("pve", "pve_rights", "agent", "agent_version", "host_tools", "pbs", "pbs_rights", "clock")


def run_all(settings: Settings) -> list[Item]:
    """In parallel: the page waits for the slowest system, not for the sum."""
    uses_pbs = get_engine().uses_pbs
    jobs: list[Callable[[], list[Item]]] = [lambda: _proxmox(settings), lambda: _agent(settings, not uses_pbs)]
    if uses_pbs:
        jobs.append(lambda: _pbs(settings))
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        items = [item for group in pool.map(lambda job: job(), jobs) for item in group]
    return sorted(items, key=lambda item: ORDER.index(item["key"]))
