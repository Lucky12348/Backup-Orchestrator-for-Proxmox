"""Settings › About (Phase 5j): PBO's version, the agents', and whether a
newer release exists.

The installed version is the `VERSION` file the installer / `update` writes at
the root of the install ("v0.3.0", "main@1a2b3c4", "local-…"). The latest
release of the chosen channel is asked to the source of `update` (GitHub, or
what root wrote in /etc/pbo/update.conf), at most every 6 hours; any failure just
says "unknown" — the page never depends on the Internet.
"""

from __future__ import annotations

import os
import re
import threading
import time
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import versions
from app.core.config import get_settings
from app.models import RegisteredAgent

REPOSITORY = "Lucky12348/Backup-Orchestrator-for-Proxmox"
RELEASES_PAGE = f"https://github.com/{REPOSITORY}/releases"
CACHE_SECONDS = 6 * 3600
RETRY_SECONDS = 15 * 60  # after a failure
NOTES_LIMIT = 4000
UPDATE_CONF = Path(os.getenv("PBO_UPDATE_CONF", "/etc/pbo/update.conf"))
_cache: dict[str, Any] = {"at": 0.0, "value": None, "source": None}
_lock = threading.Lock()


def installed_version() -> str:
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "VERSION"
        if candidate.is_file():
            text = candidate.read_text(encoding="utf-8").strip()
            if text:
                return text
    return "dev"


def links(version: str) -> dict[str, str]:
    """The documentation is the one of the installed version; a branch or a local
    archive has no tag of its own."""
    ref = version if versions.parse(version) is not None else "main"
    return {
        "repository": f"https://github.com/{REPOSITORY}",
        "releases": RELEASES_PAGE,
        "docs": f"https://github.com/{REPOSITORY}/tree/{ref}/docs",
    }


def update_available(installed: str, latest: str | None) -> bool | None:
    """True / False when both are release versions, None otherwise (a branch install)."""
    order = versions.compare(latest, installed)
    return None if order is None else order > 0


def releases_url() -> str:
    """The list `update` reads too: same file, same rules (pbo_read_update_conf)."""
    repository, base = REPOSITORY, ""
    try:
        lines = UPDATE_CONF.read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError):
        lines = []
    for line in lines:
        key, _, value = line.partition("=")
        if key == "REPO" and re.fullmatch(r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+", value):
            repository = value
        elif key == "RELEASES_URL" and re.fullmatch(r"https?://[A-Za-z0-9.:/_-]+", value):
            base = value.rstrip("/")
    return f"{base}/releases" if base else f"https://api.github.com/repos/{repository}/releases?per_page=50"


def plain_notes(text: Any) -> tuple[str, bool]:
    """Release notes as plain text (no HTML, no image, no link target), and
    whether they were cut. The UI shows them as text only."""
    clean = re.sub(r"<!--.*?-->", "", str(text or ""), flags=re.DOTALL)
    clean = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", clean)
    clean = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", clean)
    clean = re.sub(r"</?[A-Za-z][^>]*>", "", clean)
    clean = "".join(char for char in clean.replace("\r\n", "\n") if char == "\n" or char.isprintable())
    clean = re.sub(r"\n{3,}", "\n\n", clean).strip()
    if len(clean) <= NOTES_LIMIT:
        return clean, False
    return clean[:NOTES_LIMIT].rsplit("\n", 1)[0].rstrip(), True


def _https(url: Any) -> str:
    return url if isinstance(url, str) and url.startswith("https://") else RELEASES_PAGE


def latest_release(*, refresh: bool = False, fetch: Any = None) -> dict[str, Any] | None:
    """The newest release of the channel. None: not known."""
    channel = get_settings().update_channel
    source = (releases_url(), channel)
    with _lock:
        kept = CACHE_SECONDS if _cache["value"] is not None else RETRY_SECONDS
        if not refresh and _cache["source"] == source and time.monotonic() - _cache["at"] < kept:
            return _cache["value"]
    value = None
    try:
        if fetch is not None:
            data = fetch()
        else:
            response = httpx.get(source[0], timeout=5, headers={"Accept": "application/vnd.github+json"})
            response.raise_for_status()
            data = response.json()
        release = versions.pick(data, channel)
        if release is not None:
            notes, cut = plain_notes(release.get("body"))
            value = {
                "version": release["tag_name"],
                "url": _https(release.get("html_url")),
                "published_at": release.get("published_at"),
                "prerelease": versions.is_preview(release["tag_name"]),
                "notes": notes,
                "notes_truncated": cut,
            }
    except Exception:  # noqa: BLE001 — offline, rate-limited… the page stays usable
        value = None
    with _lock:
        _cache.update(at=time.monotonic(), value=value, source=source)
    return value


def about(db: Session, *, refresh: bool = False) -> dict[str, Any]:
    from app.services.agent_bootstrap import shipped_agent

    version = installed_version()
    latest = latest_release(refresh=refresh)
    try:
        package = shipped_agent()
        shipped = {"version": str(package["version"]), "build_id": str(package["build_id"])} if package else None
    except Exception:  # noqa: BLE001
        shipped = None
    agents = [
        {
            "role": agent.role,
            "hostname": agent.hostname,
            "version": agent.agent_version,
            "build_id": agent.build_id,
            "up_to_date": bool(shipped and agent.build_id == shipped["build_id"]),
            "last_seen_at": agent.last_seen_at,
        }
        for agent in db.scalars(select(RegisteredAgent).where(RegisteredAgent.revoked_at.is_(None)).order_by(RegisteredAgent.role))
    ]
    return {
        "version": version,
        "backup_mode": get_settings().backup_mode,
        "latest": latest,
        "update_available": update_available(version, latest["version"] if latest else None),
        "agent_build": shipped,
        "agents": agents,
        "links": links(version),
        "update_command": "update",
    }
