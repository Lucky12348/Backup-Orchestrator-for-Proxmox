from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class DirectDisk(Base):
    """BACKUP_MODE=direct: what PBO wrote on a disk that stays on the Proxmox
    host (services/direct_disks.py). One row per disk, none in the "pbs" mode.

    The UUIDs are chosen here BEFORE the disk is written, and the key of an
    encrypted disk is stored first: an interrupted preparation can always be
    resumed, and a disk is never encrypted with a key PBO lost. The recovery key
    is never stored.

    Schema owned by Alembic (see app/db/migrations).
    """

    __tablename__ = "direct_disks"

    id: Mapped[int] = mapped_column(primary_key=True)
    disk_id: Mapped[int] = mapped_column(ForeignKey("external_disks.id"), nullable=False, unique=True)

    # The preparation in use (`prepared_at` set) …
    partuuid: Mapped[str | None] = mapped_column(String(36))
    fs_uuid: Mapped[str | None] = mapped_column(String(36))
    luks_uuid: Mapped[str | None] = mapped_column(String(36))
    key_encrypted: Mapped[str | None] = mapped_column(Text)
    prepared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False))
    recovery_set_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False))
    # … and the one being written, same fields (`key_encrypted` included). It
    # replaces the first only once the agent says it is finished.
    pending: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    # Last known state on the host.
    mounted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    volume_missing: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Proxmox storage created by PBO for this disk; recorded before it is created.
    storage_id: Mapped[str | None] = mapped_column(String(64))
    storage_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    storage_error: Mapped[str | None] = mapped_column(String(64))
    # {"kind", "status", "step", "started_at", "finished_at", "code", "params", "run_id"}: never a key.
    operation: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    disk = relationship("ExternalDisk", back_populates="direct")

    @property
    def encrypted(self) -> bool:
        return self.luks_uuid is not None

    @property
    def state(self) -> str:
        """unprepared | ready (not encrypted) | locked (encrypted) | mounted."""
        if self.mounted:
            return "mounted"
        if self.prepared_at is None or self.volume_missing:
            return "unprepared"
        return "locked" if self.encrypted else "ready"

    def is_ejecting(self) -> bool:
        operation = self.operation or {}
        return operation.get("kind") == "eject" and operation.get("status") == "running"

    def public(self) -> dict:
        """For the API: no UUID, no key."""
        return {
            "state": self.state,
            "encrypted": self.encrypted,
            "recovery_set": self.recovery_set_at is not None,
            "volume_missing": self.volume_missing,
            "resumable": self.pending is not None,
            "storage_id": self.storage_id,
            "storage_enabled": self.storage_enabled,
            "storage_error": self.storage_error,
            "operation": self.operation,
        }
