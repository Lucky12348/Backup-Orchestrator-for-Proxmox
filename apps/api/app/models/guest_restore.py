from datetime import datetime

from sqlalchemy import JSON, BigInteger, Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class GuestRestore(Base):
    """One VM or container restored by a run (services/guest_restores.py).

    Written before Proxmox is asked anything, then as it goes: a restart of PBO
    finds the same task again (`launching_at`, `upid`), and the cleanup only
    touches what this very restore created (`before` = what was there). It
    outlives its run: `run_id` is cleared when the run is deleted.

    Schema owned by Alembic (see app/db/migrations).
    """

    __tablename__ = "guest_restores"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("external_backup_runs.id"), index=True)
    disk_id: Mapped[int | None] = mapped_column(ForeignKey("external_disks.id"), index=True)  # None: from PBS
    partuuid: Mapped[str | None] = mapped_column(String(36))

    # The backup, and what the operator asked.
    # Direct mode: a file name; PBS mode: "vm/100/2026-12-25T10:00:00Z".
    file_name: Mapped[str] = mapped_column(String(128), nullable=False)
    copy_id: Mapped[int | None] = mapped_column(Integer)  # its DirectCopy; None = not made by PBO
    guest: Mapped[str] = mapped_column(String(64), nullable=False)  # the machine saved: "vm/100"
    name: Mapped[str | None] = mapped_column(String(255))
    vmid: Mapped[str] = mapped_column(String(9), nullable=False)  # the number it is restored to
    replace: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    storage: Mapped[str | None] = mapped_column(String(100))  # None = the storages it came from
    confirm_name: Mapped[str | None] = mapped_column(String(255))
    snapshots: Mapped[list | None] = mapped_column(JSON, nullable=True)  # their loss was announced
    unique: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)  # new MAC addresses

    # waiting | running | done | failed | cancelled | interrupted
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="waiting")
    launching_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False))
    upid: Mapped[str | None] = mapped_column(String(255))
    log_line: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False))
    # {"storages": [...], "volumes": {storage content}, "slots": {slot: volume}}
    # read just before the task.
    before: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # After a success, {slot: [volume named in the backup, volume it became]}.
    volumes: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    # What is left after a failure: removed | left | unsure | intact | locked |
    # lost (the machine to replace is no longer usable); `commands` finish the job.
    outcome: Mapped[str | None] = mapped_column(String(16))
    commands: Mapped[list | None] = mapped_column(JSON, nullable=True)
    clean_pending: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    code: Mapped[str | None] = mapped_column(String(64))
    reason: Mapped[str | None] = mapped_column(Text)

    # Reading a backup PBO did not make: same fields as DirectCopy, for direct_verify.
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    written_bytes: Mapped[int | None] = mapped_column(BigInteger)
    percent: Mapped[float | None] = mapped_column(Float)
    speed: Mapped[str | None] = mapped_column(String(64))
    sha256: Mapped[str | None] = mapped_column(String(64))
    verify_result: Mapped[str | None] = mapped_column(String(16))
    verify_code: Mapped[str | None] = mapped_column(String(64))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False))

    @property
    def is_vm(self) -> bool:
        return self.guest.startswith("vm/")

    @property
    def target(self) -> str:
        return f"{self.guest.split('/', 1)[0]}/{self.vmid}"

    @property
    def is_damaged(self) -> bool:
        return self.verify_result in {"damaged", "read_error"}
