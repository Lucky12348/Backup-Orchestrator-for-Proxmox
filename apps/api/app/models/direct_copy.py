from datetime import datetime

from sqlalchemy import JSON, BigInteger, Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class DirectCopy(Base):
    """BACKUP_MODE=direct: one VM or container copied by a run with vzdump
    (services/direct_backup.py).

    Written before the task starts, then as it goes, for three uses: go on after
    a restart of PBO without starting the same copy twice (`launching_at`,
    `upid`), remove an unfinished file by its exact name (`unfinished`), and
    tell PBO's own backups from the ones added by hand (`file_name`). It outlives
    its run: `run_id` is cleared when the run is deleted.

    Schema owned by Alembic (see app/db/migrations).
    """

    __tablename__ = "direct_copies"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("external_backup_runs.id"), index=True)
    disk_id: Mapped[int] = mapped_column(ForeignKey("external_disks.id"), nullable=False, index=True)
    # The volume it was written on: a disk prepared again is another one.
    partuuid: Mapped[str | None] = mapped_column(String(36))
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    guest: Mapped[str] = mapped_column(String(64), nullable=False)  # "vm/100", "ct/101"
    name: Mapped[str | None] = mapped_column(String(255))

    # waiting | running | done | failed | cancelled | interrupted | skipped
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="waiting")
    launching_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False))
    upid: Mapped[str | None] = mapped_column(String(255))
    log_line: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # lines of its log already read
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False))
    # Name of the finished backup, and the exact temporary names of the same task.
    file_name: Mapped[str | None] = mapped_column(String(128))
    unfinished: Mapped[list | None] = mapped_column(JSON, nullable=True)
    clean_pending: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # vzdump leaves its .log next to an unfinished copy: still to remove.
    log_pending: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # The finished file, as last seen on the disk: gone (retention or by hand),
    # protected in Proxmox.
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False))
    protected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # Verification (services/direct_verify.py). `verify_result`: ok | damaged |
    # read_error | unverified; `verify_code` says why it is not "ok". `sha256` is
    # the one of the file when it was found good, never replaced afterwards.
    sha256: Mapped[str | None] = mapped_column(String(64))
    verify_result: Mapped[str | None] = mapped_column(String(16))
    verify_code: Mapped[str | None] = mapped_column(String(64))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False))

    size_bytes: Mapped[int | None] = mapped_column(BigInteger)  # the finished file
    written_bytes: Mapped[int | None] = mapped_column(BigInteger)  # so far
    used_before: Mapped[int | None] = mapped_column(BigInteger)  # used on the disk when it started
    percent: Mapped[float | None] = mapped_column(Float)  # VM only: vzdump gives none for a container
    speed: Mapped[str | None] = mapped_column(String(64))
    code: Mapped[str | None] = mapped_column(String(64))
    reason: Mapped[str | None] = mapped_column(Text)
    # [{"volume", "path", "reason"}]: what vzdump leaves out (services/guest_volumes.py).
    excluded: Mapped[list | None] = mapped_column(JSON, nullable=True)

    @property
    def vmid(self) -> str:
        return self.guest.split("/", 1)[1]

    @property
    def is_vm(self) -> bool:
        return self.guest.startswith("vm/")

    @property
    def is_damaged(self) -> bool:
        """Not a backup one can count on, whatever the reason."""
        return self.verify_result in {"damaged", "read_error"}

    def public(self) -> dict:
        return {
            "group": self.guest,
            "name": self.name,
            "status": self.status,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "size_bytes": self.size_bytes,
            "written_bytes": self.written_bytes,
            "percent": self.percent,
            "speed": self.speed,
            "code": self.code,
            "reason": self.reason,
            "verify_result": self.verify_result,
            "verify_code": self.verify_code,
            "verified_at": self.verified_at,
            "excluded": self.excluded or [],
        }
