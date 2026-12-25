from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class ExternalDisk(Base):
    __tablename__ = "external_disks"

    id: Mapped[int] = mapped_column(primary_key=True)
    serial_number: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    reported_serial_number: Mapped[str | None] = mapped_column(String(255))
    reported_display_name: Mapped[str | None] = mapped_column(String(255))
    reported_model_name: Mapped[str | None] = mapped_column(String(255))
    reported_mount_path: Mapped[str | None] = mapped_column(String(255))
    canonical_serial_number: Mapped[str | None] = mapped_column(String(255), index=True)
    serial_aliases: Mapped[list[str] | None] = mapped_column(JSON)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    capacity_gb: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    connected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    dedicated_backup_disk: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    allow_existing_data: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    preferred_root_path: Mapped[str | None] = mapped_column(String(255))
    notes: Mapped[str | None] = mapped_column(Text)
    filesystem_type: Mapped[str | None] = mapped_column(String(64))
    model_name: Mapped[str | None] = mapped_column(String(255))
    mount_path: Mapped[str | None] = mapped_column(String(255))
    filesystem_total_gb: Mapped[int | None] = mapped_column(Integer)
    filesystem_used_gb: Mapped[int | None] = mapped_column(Integer)
    filesystem_free_gb: Mapped[int | None] = mapped_column(Integer)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False))
    detection_reason: Mapped[str | None] = mapped_column(String(255))
    candidate_type: Mapped[str | None] = mapped_column(String(64))
    trusted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    usable_capacity_gb: Mapped[int | None] = mapped_column(Integer)
    reserved_capacity_gb: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    planning_notes: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="seed")
    reported_by_hostname: Mapped[str | None] = mapped_column(String(255))
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    handoff_status: Mapped[str | None] = mapped_column(String(32))
    proxmox_usb_mapping: Mapped[str | None] = mapped_column(String(255))
    pbs_handoff_slot: Mapped[str | None] = mapped_column(String(32))
    pbs_visible: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    pbs_device_path: Mapped[str | None] = mapped_column(String(255))
    pbs_datastore_name: Mapped[str | None] = mapped_column(String(255))
    pbs_mount_path: Mapped[str | None] = mapped_column(String(512))
    pbs_filesystem_type: Mapped[str | None] = mapped_column(String(64))
    # PBO marker (Phase 6c): filesystem UUID + on-device path of the datastore
    # PBO created/reused on this disk; allows re-creating a deleted PBS config
    # with reuse-datastore, never by formatting.
    pbs_backing_device: Mapped[str | None] = mapped_column(String(128), nullable=True)
    pbs_datastore_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    # Where that proof comes from: created | pbs_config | run_log (services/pbs_marker.py).
    pbs_marker_source: Mapped[str | None] = mapped_column(String(16), nullable=True)
    pbs_marker_recorded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)
    prepared_as_pbs_datastore: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    presence_state: Mapped[str] = mapped_column(String(16), nullable=False, default="absent")
    # Physical USB port reported by the host agent (sysfs): {"port_id": "2-3",
    # "busnum": 2, "devpath": "3", "device": "sdb", "vendor_id", "product_id",
    # "serial", "id_path"…}. Used for a deterministic USB passthrough.
    usb_location: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    usb_location_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)
    # Last eject: a USB device that arrives well after it was plugged by hand (services/disks.py).
    ejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)
    last_detection_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False))
    # Operator decision on a detected disk: None, "ignored" (until it is
    # plugged again) or "rejected" (always). Approval is `trusted`.
    operator_decision: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # Partitions seen by the host agent: [{"name", "filesystem_type",
    # "size_gb", "label", "mount_path"}], shown before approval.
    partitions: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # --- Phase 5f: disk profile -------------------------------------------------
    color: Mapped[str | None] = mapped_column(String(16), nullable=True)
    location_note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # File name in <data dir>/disk-photos (re-encoded by the API, never the upload).
    photo_file: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # Hardware read by the host agent (lsblk ROTA/TRAN, sysfs USB speed, smartctl).
    rotational: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    transport: Mapped[str | None] = mapped_column(String(32), nullable=True)
    usb_speed_mbps: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # ok | warning | danger | unknown (USB bridge without SMART, no smartctl).
    smart_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    smart_details: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    smart_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)
    # PBS prune options applied on this disk's datastore after each sync.
    retention: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # VM/CT on the disk, read in PBS while mounted (shown while unplugged).
    contents_cache: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    contents_cached_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)
    # [{"at", "used_gb", "total_gb"}], one sample per day at most.
    usage_history: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # Highest usage alert already notified (80 / 90), reset below 80 %.
    usage_alert_level: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Unplugged while mounted on PBS or during a run: a PBS verify is advised.
    verify_recommended: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    unsafe_removal_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)
    # B46: pulled out before its datastore was unmounted during a run: the copy
    # is not guaranteed, the next backup starts with a full verification.
    verify_required: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # B47: versions a verify could not check: [{key, group, time, reason, in_source}].
    damaged_snapshots: Mapped[list | None] = mapped_column(JSON, nullable=True)

    assignments = relationship("DiskAssignment", back_populates="disk", cascade="all, delete-orphan")
    # BACKUP_MODE=direct only (models/direct_disk.py).
    direct = relationship("DirectDisk", back_populates="disk", uselist=False, lazy="selectin", passive_deletes="all")

    @property
    def status(self) -> str:
        from app.services.disk_events import disk_status

        return disk_status(self)

    @property
    def direct_disk(self) -> dict | None:
        """State of a disk kept on the Proxmox host, without its keys."""
        return self.direct.public() if self.direct is not None else None

    @property
    def reject_reason(self) -> str | None:
        from app.services.disk_events import reject_reason

        return reject_reason(self)

    @property
    def min_size_gb(self) -> int:
        """Minimum size setting (MIN_DISK_SIZE_GIB), shown next to a too-small disk's size."""
        from app.services.disk_events import min_disk_size_gib

        return min_disk_size_gib()

    # --- Phase 5f (derived, read by ExternalDiskRead) ------------------------------
    @property
    def kind(self) -> str:
        from app.services.disk_profile import kind_of

        return kind_of(self)

    @property
    def photo_version(self) -> str | None:
        """Changes with each upload (cache-busting `?v=` of the photo URL)."""
        return self.photo_file

    @property
    def effective_retention(self) -> dict:
        from app.services.disk_profile import retention_of

        return retention_of(self)
