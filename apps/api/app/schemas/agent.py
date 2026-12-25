from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.base import UTCDateTimeModel

class AgentHeartbeatCreate(BaseModel):
    hostname: str = Field(max_length=255)
    agent_version: str = Field(max_length=64)
    observed_at: datetime
    # Build of the running agent code (BUILD_ID of its release); absent on
    # agents older than the self-update (Phase 5g).
    build_id: str | None = Field(default=None, max_length=64, pattern=r"^[0-9a-f]+$")


class AgentUsbLocation(BaseModel):
    """Physical USB port of the disk, read by the host agent in sysfs."""

    busnum: int = Field(ge=0, le=999)
    devpath: str = Field(pattern=r"^\d+(?:\.\d+)*$", max_length=64)
    port_id: str = Field(pattern=r"^\d+-\d+(?:\.\d+)*$", max_length=70)
    device: str | None = Field(default=None, max_length=32)
    vendor_id: str | None = Field(default=None, max_length=16)
    product_id: str | None = Field(default=None, max_length=16)
    serial: str | None = Field(default=None, max_length=255)
    manufacturer: str | None = Field(default=None, max_length=255)
    product: str | None = Field(default=None, max_length=255)
    id_path: str | None = Field(default=None, max_length=255)
    # Negotiated link speed in Mbit/s (sysfs `speed`: 1.5, 12, 480, 5000…).
    speed_mbps: float | None = Field(default=None, ge=0, le=100000)
    # When this USB device arrived on the bus; None if unknown, or since the start of the host.
    plugged_at: datetime | None = None


class AgentPartition(BaseModel):
    name: str = Field(default="", max_length=255)
    filesystem_type: str | None = Field(default=None, max_length=64)
    size_gb: int = Field(default=0, ge=0)
    label: str | None = Field(default=None, max_length=255)
    mount_path: str | None = Field(default=None, max_length=512)


class AgentSmart(BaseModel):
    """SMART health read by the host agent (smartctl) when the disk is plugged."""

    status: Literal["ok", "warning", "danger", "unknown"]
    reasons: list[str] = Field(default_factory=list, max_length=16)
    reallocated: int | None = Field(default=None, ge=0)
    pending: int | None = Field(default=None, ge=0)
    uncorrectable: int | None = Field(default=None, ge=0)
    media_errors: int | None = Field(default=None, ge=0)
    temperature_c: int | None = None
    power_on_hours: int | None = Field(default=None, ge=0)
    checked_at: datetime | None = None
    message: str | None = Field(default=None, max_length=255)


class AgentDiskReportItem(BaseModel):
    serial_number: str = Field(max_length=255)
    display_name: str = Field(max_length=255)
    model_name: str | None = Field(default=None, max_length=255)
    capacity_gb: int = Field(ge=0)
    filesystem_total_gb: int | None = Field(default=None, ge=0)
    filesystem_used_gb: int | None = Field(default=None, ge=0)
    filesystem_free_gb: int | None = Field(default=None, ge=0)
    filesystem_type: str | None = Field(default=None, max_length=64)
    mount_path: str | None = Field(default=None, max_length=255)
    detection_reason: str | None = Field(default=None, max_length=255)
    candidate_type: str | None = Field(default=None, max_length=64)
    trusted: bool = False
    connected: bool
    usb_location: AgentUsbLocation | None = None
    # None from agents older than Phase 5b (unknown, not "no partition").
    partitions: list[AgentPartition] | None = Field(default=None, max_length=64)
    # Phase 5f (None from older agents = unknown).
    rotational: bool | None = None
    transport: str | None = Field(default=None, max_length=32)
    smart: AgentSmart | None = None


class AgentUsbDevice(BaseModel):
    """A USB device present on the host (sysfs), Phase 5f.2."""

    port_id: str = Field(max_length=70)
    vendor_id: str | None = Field(default=None, max_length=16)
    product_id: str | None = Field(default=None, max_length=16)
    serial: str | None = Field(default=None, max_length=255)
    product: str | None = Field(default=None, max_length=255)


class AgentHotplugEvent(BaseModel):
    """A USB disk udev event seen by the agent since its previous report."""

    action: Literal["added", "removed"]
    serial: str = Field(max_length=255)
    model: str | None = Field(default=None, max_length=255)


class AgentDiskReportCreate(BaseModel):
    hostname: str = Field(max_length=255)
    observed_at: datetime
    disks: list[AgentDiskReportItem]
    # What triggered the report: "timer" (periodic) or "udev" (hot-plug).
    trigger: Literal["timer", "udev", "manual"] | None = None
    hotplug: list[AgentHotplugEvent] = Field(default_factory=list, max_length=64)
    # USB devices present on the host; None from agents older than 5f.2 (no verdict).
    usb_devices: list[AgentUsbDevice] | None = Field(default=None, max_length=256)


class AgentHeartbeatRead(UTCDateTimeModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    hostname: str
    agent_version: str
    observed_at: datetime


class AgentStatusRead(UTCDateTimeModel):
    connected: bool
    hostname: str | None
    last_heartbeat_at: datetime | None
    last_report_at: datetime | None
    status: str
    stale_after_minutes: int
    last_seen_age_seconds: int | None
