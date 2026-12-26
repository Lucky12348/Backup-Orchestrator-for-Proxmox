"""Operator settings stored in the `app_settings` table.

* `SETTING_SPECS` is the registry of every database-backed setting: its key
  (also the legacy environment variable name), the matching `Settings` field,
  its type, whether it is secret, and its UI group.
* Secret values are encrypted (see app/core/security.py) and never returned by
  the API: reads expose only whether they are set.
* `import_settings_from_env()` runs once, on the first start after upgrade, to
  copy an existing `.env` into the database. After that the environment is no
  longer read for these keys.
* `activate_settings_store()` makes `app.core.config.get_settings()` overlay
  stored values on top of the environment bootstrap values.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, fields, replace
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import BACKUP_MODE_DIRECT, BACKUP_MODE_PBS, Settings, invalidate_settings_cache, parse_bool, set_settings_overlay_loader
from app.core.security import SecretDecryptionError, decrypt_value, encrypt_value
from app.models.app_setting import AppSetting

logger = logging.getLogger(__name__)

ENV_IMPORT_MARKER_KEY = "meta.env_import_done"
RUN_HISTORY_DAY_CHOICES = (30, 90, 180, 365)
RETENTION_LIMIT = 1000
MAX_AUTH_TOKEN_EXPIRE_MINUTES = 180


@dataclass(frozen=True)
class SettingSpec:
    key: str
    field: str
    type: type
    group: str
    secret: bool = False
    choices: tuple[str, ...] | None = None
    # Decided in the first-run wizard: readable, never written by `update_settings`.
    read_only: bool = False


def _spec(
    key: str, type_: type, group: str, *, secret: bool = False, choices: tuple[str, ...] | None = None, read_only: bool = False
) -> SettingSpec:
    return SettingSpec(key=key, field=key.lower(), type=type_, group=group, secret=secret, choices=choices, read_only=read_only)


PBS_MODE_AGENT = "agent"
PBS_MODE_API = "api"



SETTING_SPECS: tuple[SettingSpec, ...] = (
    _spec("AUTH_TOKEN_EXPIRE_MINUTES", int, "auth"),
    _spec("TIMEZONE", str, "general"),
    _spec("BACKUP_MODE", str, "general", choices=(BACKUP_MODE_PBS, BACKUP_MODE_DIRECT), read_only=True),
    # Proxmox VE
    _spec("PVE_API_URL", str, "proxmox"),
    _spec("PVE_API_TOKEN_ID", str, "proxmox"),
    _spec("PVE_API_TOKEN_SECRET", str, "proxmox", secret=True),
    _spec("PVE_VERIFY_SSL", bool, "proxmox"),
    _spec("PVE_FINGERPRINT", str, "proxmox"),
    _spec("PVE_NODE_NAME", str, "proxmox"),
    _spec("PBS_EXECUTION_VM_ID", int, "proxmox"),
    _spec("PBS_EXECUTION_VM_NODE", str, "proxmox"),
    # Proxmox Backup Server
    _spec("PBS_API_URL", str, "pbs"),
    _spec("PBS_TOKEN_ID", str, "pbs"),
    _spec("PBS_TOKEN_SECRET", str, "pbs", secret=True),
    _spec("PBS_VERIFY_SSL", bool, "pbs"),
    _spec("PBS_FINGERPRINT", str, "pbs"),
    _spec("PBS_DATASTORE", str, "pbs"),
    _spec("PBS_MODE", str, "pbs", choices=(PBS_MODE_API, PBS_MODE_AGENT)),
    _spec("PBS_TASK_TIMEOUT_SECONDS", float, "pbs"),
    _spec("PBS_EJECT_TIMEOUT_SECONDS", float, "pbs"),
    # Agents
    _spec("HOST_AGENT_BASE_URL", str, "agents"),
    _spec("HOST_AGENT_TOKEN", str, "agents", secret=True),
    _spec("HOST_AGENT_TIMEOUT_SECONDS", float, "agents"),
    _spec("PBS_AGENT_BASE_URL", str, "agents"),
    _spec("PBS_AGENT_TOKEN", str, "agents", secret=True),
    _spec("PBS_AGENT_TIMEOUT_SECONDS", float, "agents"),
    _spec("EXTERNAL_BACKUP_CALLBACK_BASE_URL", str, "agents"),
    _spec("AGENT_STALE_AFTER_MINUTES", int, "agents"),
    _spec("AUTO_UPDATE_AGENTS", bool, "agents"),
    # Updates of PBO itself
    _spec("UPDATE_CHANNEL", str, "updates", choices=("stable", "beta")),
    _spec("AUTO_UPDATE_APP", bool, "updates"),
    _spec("AUTO_UPDATE_DAY", str, "updates", choices=("any", "mon", "tue", "wed", "thu", "fri", "sat", "sun")),
    _spec("AUTO_UPDATE_TIME", str, "updates"),
    SettingSpec("AGENT_LOOP_DATASTORE_SIZE_GB", "external_loop_datastore_size_gb", int, "agents"),
    # General (Phase 5j)
    _spec("UI_DATE_FORMAT", str, "general", choices=("auto", "dmy", "mdy", "ymd")),
    _spec("UI_TIME_FORMAT", str, "general", choices=("24h", "12h")),
    _spec("UI_HOME_PAGE", str, "general", choices=("dashboard", "disks", "planning", "activity", "resources")),
    _spec("PUBLIC_URL", str, "general"),
    # Appearance
    _spec("UI_STYLE", str, "appearance", choices=("console", "bay", "matrix", "phrase", "classic")),
    _spec("UI_THEME", str, "appearance", choices=("system", "light", "dark")),
    _spec("UI_ACCENT", str, "appearance", choices=("steel", "teal", "green", "amber", "rose", "violet")),
    _spec("UI_DENSITY", str, "appearance", choices=("comfortable", "compact")),
    _spec("UI_SIDEBAR_COLLAPSED", bool, "appearance"),
    _spec("UI_REDUCE_MOTION", str, "appearance", choices=("system", "on", "off")),
    # Backups
    _spec("DEFAULT_VERIFY_AFTER_BACKUP", bool, "backups"),
    _spec("DEFAULT_EJECT_AT_END", bool, "backups"),
    _spec("DEFAULT_RETENTION_KEEP_LAST", int, "backups"),
    _spec("DEFAULT_RETENTION_KEEP_WEEKLY", int, "backups"),
    _spec("DEFAULT_RETENTION_KEEP_MONTHLY", int, "backups"),
    _spec("ROTATION_STALE_DAYS", int, "backups"),
    _spec("MIN_DISK_SIZE_GIB", int, "backups"),
    # History retention
    _spec("RUN_HISTORY_MODE", str, "retention", choices=("keep_all", "days", "per_disk")),
    _spec("RUN_HISTORY_DAYS", int, "retention"),
    _spec("RUN_HISTORY_KEEP_PER_DISK", int, "retention"),
    _spec("RUN_LOG_DETAIL_DAYS", int, "retention"),
    # Inventory sync
    _spec("AUTO_SYNC_ENABLED", bool, "sync"),
    _spec("PROXMOX_SYNC_INTERVAL_SECONDS", int, "sync"),
    _spec("PBS_SYNC_INTERVAL_SECONDS", int, "sync"),
)

SPECS_BY_KEY: dict[str, SettingSpec] = {spec.key: spec for spec in SETTING_SPECS}
_SETTINGS_FIELDS = {f.name for f in fields(Settings)}
assert all(spec.field in _SETTINGS_FIELDS for spec in SETTING_SPECS), "SETTING_SPECS out of sync with Settings"


class SettingValidationError(ValueError):
    pass


def _default_for(spec: SettingSpec) -> Any:
    return Settings.__dataclass_fields__[spec.field].default


def coerce_value(spec: SettingSpec, raw: Any) -> Any:
    """Validate and convert an API/env value to the spec type."""
    try:
        if spec.type is bool:
            if isinstance(raw, bool):
                return raw
            if isinstance(raw, str) and raw.strip().lower() in {"1", "true", "yes", "on", "0", "false", "no", "off"}:
                return parse_bool(raw)
            raise ValueError("expected a boolean")
        if spec.type is int:
            if isinstance(raw, bool):
                raise ValueError("expected an integer")
            value = int(str(raw).strip())
        elif spec.type is float:
            if isinstance(raw, bool):
                raise ValueError("expected a number")
            value = float(str(raw).strip())
        else:
            if not isinstance(raw, str):
                raise ValueError("expected a string")
            value = raw if spec.secret else raw.strip()
    except (TypeError, ValueError) as exc:
        raise SettingValidationError(f"{spec.key}: {exc}") from exc

    if spec.choices is not None and value not in spec.choices:
        raise SettingValidationError(f"{spec.key}: must be one of {', '.join(spec.choices)}")
    if spec.type in (int, float) and value < 0:
        raise SettingValidationError(f"{spec.key}: must not be negative")
    if spec.key == "AUTH_TOKEN_EXPIRE_MINUTES" and not 5 <= value <= MAX_AUTH_TOKEN_EXPIRE_MINUTES:
        raise SettingValidationError(f"{spec.key}: must be between 5 and {MAX_AUTH_TOKEN_EXPIRE_MINUTES}")
    if spec.key == "ROTATION_STALE_DAYS" and not 1 <= value <= 365:
        raise SettingValidationError(f"{spec.key}: must be between 1 and 365")
    if spec.key == "MIN_DISK_SIZE_GIB" and not 1 <= value <= 65536:
        raise SettingValidationError(f"{spec.key}: must be between 1 and 65536")
    if spec.key == "PUBLIC_URL" and value and not re.match(r"^https?://[^\s/]+(/[^\s]*)?$", value):
        raise SettingValidationError(f"{spec.key}: must be an http(s) URL")
    if spec.key == "AUTO_UPDATE_TIME" and not re.fullmatch(r"([01][0-9]|2[0-3]):[0-5][0-9]", value):
        raise SettingValidationError(f"{spec.key}: must be a time (HH:MM)")
    if spec.key == "RUN_HISTORY_DAYS" and value not in RUN_HISTORY_DAY_CHOICES:
        raise SettingValidationError(f"{spec.key}: must be one of {', '.join(map(str, RUN_HISTORY_DAY_CHOICES))}")
    if spec.key == "RUN_HISTORY_KEEP_PER_DISK" and not 1 <= value <= 10000:
        raise SettingValidationError(f"{spec.key}: must be between 1 and 10000")
    if spec.key == "RUN_LOG_DETAIL_DAYS" and not 0 <= value <= 3650:
        raise SettingValidationError(f"{spec.key}: must be between 0 and 3650")
    if spec.key.startswith("DEFAULT_RETENTION_KEEP_") and value > RETENTION_LIMIT:
        raise SettingValidationError(f"{spec.key}: must be at most {RETENTION_LIMIT}")
    return value


def _serialize(spec: SettingSpec, value: Any) -> str:
    if spec.type is bool:
        return "true" if value else "false"
    text = str(value)
    return encrypt_value(text) if spec.secret else text


def _deserialize(spec: SettingSpec, stored: str) -> Any:
    raw = decrypt_value(stored) if spec.secret else stored
    return coerce_value(spec, raw)


def load_overrides(db: Session) -> dict[str, Any]:
    """Stored values as `Settings` field overrides. Unreadable rows are skipped."""
    overrides: dict[str, Any] = {}
    rows = db.scalars(select(AppSetting).where(AppSetting.key.in_([*SPECS_BY_KEY, BACKUP_MODE_OPEN_KEY]))).all()
    if any(row.key == BACKUP_MODE_OPEN_KEY for row in rows):
        overrides["backup_mode"] = ""  # not chosen yet, unless a row below says so
    for row in rows:
        if row.key == BACKUP_MODE_OPEN_KEY:
            continue
        spec = SPECS_BY_KEY[row.key]
        if row.value is None:
            continue
        try:
            overrides[spec.field] = _deserialize(spec, row.value)
        except (SecretDecryptionError, SettingValidationError) as exc:
            logger.error("Ignoring stored setting %s: %s", spec.key, exc)
    return overrides


def update_settings(db: Session, values: Mapping[str, Any], *, commit: bool = True) -> list[str]:
    """Validate and persist values keyed by setting key. `None` resets to default.

    Validation happens for every key before anything is written.
    """
    unknown = sorted(set(values) - set(SPECS_BY_KEY))
    if unknown:
        raise SettingValidationError(f"Unknown setting(s): {', '.join(unknown)}")

    prepared: dict[str, str | None] = {}
    for key, raw in values.items():
        spec = SPECS_BY_KEY[key]
        if spec.read_only:
            raise SettingValidationError(f"{key}: decided in the setup wizard, it cannot be changed here")
        if key == "TIMEZONE" and raw is not None:
            from app.core.timezones import InvalidTimezoneError, validate_timezone

            try:
                raw = validate_timezone(str(raw))
            except InvalidTimezoneError as exc:
                raise SettingValidationError(str(exc)) from exc
        prepared[key] = None if raw is None else _serialize(spec, coerce_value(spec, raw))

    for key, stored in prepared.items():
        row = db.get(AppSetting, key)
        if stored is None:
            if row is not None:
                db.delete(row)
            continue
        if row is None:
            db.add(AppSetting(key=key, value=stored, is_secret=SPECS_BY_KEY[key].secret))
        else:
            row.value = stored
            row.is_secret = SPECS_BY_KEY[key].secret
    if commit:
        db.commit()
        invalidate_settings_cache()
    return sorted(prepared)


def stored_secret(db: Session, key: str) -> str | None:
    """Decrypted secret, for server-side use only (never returned to clients)."""
    spec = SPECS_BY_KEY[key]
    if not spec.secret:
        raise ValueError(f"{key} is not a secret setting")
    row = db.get(AppSetting, key)
    if row is None or row.value is None:
        return None
    try:
        return decrypt_value(row.value)
    except SecretDecryptionError:
        return None


def load_all_overrides(db: Session) -> dict[str, Any]:
    """Stored settings + the connection of registered agents (which win over
    the static HOST_AGENT_* / PBS_AGENT_* values)."""
    from app.services.agent_registry import connection_overrides

    overrides = load_overrides(db)
    overrides.update(connection_overrides(db))
    return overrides


def effective_settings(db: Session, base: Settings | None = None) -> Settings:
    return replace(base or Settings(), **load_all_overrides(db))


def settings_view(db: Session, groups: Iterable[str] | None = None) -> list[dict[str, Any]]:
    """Client-safe listing: secrets are reported as set/unset only."""
    wanted = set(groups) if groups is not None else None
    overrides = load_overrides(db)
    items = []
    for spec in SETTING_SPECS:
        if wanted is not None and spec.group not in wanted:
            continue
        stored = spec.field in overrides
        items.append(
            {
                "key": spec.key,
                "group": spec.group,
                "type": spec.type.__name__,
                "secret": spec.secret,
                # Secrets are write-only: only `stored` tells whether one exists.
                "value": None if spec.secret else overrides.get(spec.field, _default_for(spec)),
                "stored": stored,
            }
        )
    return items


def import_settings_from_env(db: Session, environ: Mapping[str, str]) -> list[str]:
    """One-time copy of a pre-existing `.env` into the database.

    Runs only if the import marker is absent; empty or invalid values are
    skipped (and logged) so a bad legacy value cannot block startup.
    """
    if db.get(AppSetting, ENV_IMPORT_MARKER_KEY) is not None:
        return []

    values: dict[str, Any] = {}
    for spec in SETTING_SPECS:
        if spec.read_only:
            continue
        raw = environ.get(spec.key)
        if raw is None or raw.strip() == "":
            continue
        if spec.key == "AUTH_TOKEN_EXPIRE_MINUTES":
            # Legacy behaviour: oversized values were silently capped.
            try:
                raw = str(max(5, min(int(raw.strip()), MAX_AUTH_TOKEN_EXPIRE_MINUTES)))
            except ValueError:
                pass
        try:
            values[spec.key] = coerce_value(spec, raw)
        except SettingValidationError as exc:
            logger.warning("Not importing %s from environment: %s", spec.key, exc)
    if "PBS_EXECUTION_VM_NODE" not in values and "PVE_NODE_NAME" in values:
        # Historical fallback: the PBS VM node defaulted to PVE_NODE_NAME.
        values["PBS_EXECUTION_VM_NODE"] = values["PVE_NODE_NAME"]

    imported = update_settings(db, values, commit=False)
    db.add(AppSetting(key=ENV_IMPORT_MARKER_KEY, value=",".join(imported), is_secret=False))
    db.commit()
    invalidate_settings_cache()
    if imported:
        logger.info("Imported %d setting(s) from the environment into the database: %s", len(imported), ", ".join(imported))
    return imported


# Present while the backup mode belongs to the first-run wizard (services/backup_mode.py):
# written once, at the first start of a new install. An install without it never
# sees the step nor changes mode.
BACKUP_MODE_OPEN_KEY = "meta.backup_mode_open"


def ensure_backup_mode(db: Session) -> str:
    """At startup. An install already in use gets "pbs" once and for all; a new one
    has no mode ("") until the wizard asks. What is stored is never moved here."""
    row = db.get(AppSetting, "BACKUP_MODE")
    if row is not None and row.value:
        return row.value
    if db.get(AppSetting, BACKUP_MODE_OPEN_KEY) is not None:
        return ""
    if _is_new_install(db):
        db.add(AppSetting(key=BACKUP_MODE_OPEN_KEY, value="1", is_secret=False))
        mode = ""
    else:
        db.merge(AppSetting(key="BACKUP_MODE", value=BACKUP_MODE_PBS, is_secret=False))
        mode = BACKUP_MODE_PBS
    db.commit()
    invalidate_settings_cache()
    return mode


def _is_new_install(db: Session) -> bool:
    """The wizard is not finished, and nothing shows an earlier use."""
    from app.models import ExternalBackupRun, ExternalDisk
    from app.services.setup_wizard import setup_completed

    imported = db.get(AppSetting, ENV_IMPORT_MARKER_KEY)
    if setup_completed(db) or (imported is not None and imported.value):
        return False
    used = select(ExternalDisk.id).where(ExternalDisk.prepared_as_pbs_datastore.is_(True)).limit(1)
    return db.scalar(used) is None and db.scalar(select(ExternalBackupRun.id).limit(1)) is None


def ensure_ui_style(db: Session) -> None:
    """At startup, once: a new install opens with "console", one already in use keeps the
    interface it knows. Then only the operator changes it."""
    if db.get(AppSetting, "UI_STYLE") is None:
        update_settings(db, {"UI_STYLE": "console" if _is_new_install(db) else "classic"})


def ensure_update_channel(db: Session, environ: Mapping[str, str]) -> None:
    """At startup: PBO_CHANNEL=beta, written by `pbo-install.sh --channel beta`, is
    where a new install starts. A channel already stored always wins."""
    if environ.get("PBO_CHANNEL", "").strip() == "beta" and db.get(AppSetting, "UPDATE_CHANNEL") is None and _is_new_install(db):
        update_settings(db, {"UPDATE_CHANNEL": "beta"})


def ensure_pbs_mode(db: Session) -> str:
    """Persist PBS_MODE once: "api" for a fresh install, "agent" for an upgrade.

    An install counts as an upgrade when a legacy .env was imported, a PBS
    agent is configured, or a disk was already prepared by the agent (those
    datastores are not removable datastores and still need the agent path).
    """
    row = db.get(AppSetting, "PBS_MODE")
    if row is not None and row.value:
        return row.value
    marker = db.get(AppSetting, ENV_IMPORT_MARKER_KEY)
    legacy = bool(marker is not None and marker.value)
    legacy = legacy or db.get(AppSetting, "PBS_AGENT_BASE_URL") is not None
    if not legacy:
        from app.models.external_disk import ExternalDisk

        legacy = db.scalar(
            select(ExternalDisk.id).where(ExternalDisk.prepared_as_pbs_datastore.is_(True)).limit(1)
        ) is not None
    mode = PBS_MODE_AGENT if legacy else PBS_MODE_API
    update_settings(db, {"PBS_MODE": mode})
    logger.info("PBS mode initialised to %r (%s install).", mode, "upgraded" if legacy else "fresh")
    return mode


def activate_settings_store(session_factory) -> None:  # noqa: ANN001
    """Make get_settings() overlay stored values (called at startup)."""

    def _load() -> dict[str, Any]:
        with session_factory() as db:
            return load_all_overrides(db)

    set_settings_overlay_loader(_load)


def validate_section(settings: Settings) -> None:
    """Rules across several settings, checked after a section is saved."""
    retention = (settings.default_retention_keep_last, settings.default_retention_keep_weekly, settings.default_retention_keep_monthly)
    if not any(retention):
        # A prune without any keep-* option would delete every snapshot.
        raise SettingValidationError("DEFAULT_RETENTION_KEEP_LAST: at least one keep option is required")
