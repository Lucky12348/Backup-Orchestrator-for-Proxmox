from datetime import datetime

from sqlalchemy import DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class AppUpdate(Base):
    """One update of PBO itself (services/app_updates.py). All dates in naive UTC.

    status: waiting (something runs: starts when it is over) | requested (root
    has the signal) | running (`update` closed the gate) | success | failed
    (nothing was changed) | rolled_back | cancelled.
    trigger: manual | auto | command (`update` started by hand).

    A row in one of the first three states keeps every new operation from
    starting (services/update_gate.py).
    """

    __tablename__ = "app_updates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trigger: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    from_version: Mapped[str] = mapped_column(String(128), nullable=False)
    to_version: Mapped[str | None] = mapped_column(String(128), nullable=True)
    requested_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Why it failed: a code of `update` or of app_updates.py, and its own words.
    code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    # What changed, kept with the update: shown once it is installed.
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=False), nullable=False, default=datetime.utcnow)
    requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)
    # The operator has seen the result.
    seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)
