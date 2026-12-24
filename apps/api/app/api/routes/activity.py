"""Activity history (moved out of the removed host ntfy relay, Phase 5j)."""

from fastapi import APIRouter, Query

from app.api.dependencies import DbSession

router = APIRouter(prefix="/activity-events", tags=["activity"])


@router.get("/feed")
def activity_feed(db: DbSession, days: int = Query(default=90, ge=1, le=366)) -> list[dict]:
    """Activity page: backups, ejects, detections, planning — newest first (Phase 6)."""
    from app.services.activity_feed import build_activity

    return build_activity(db, days=days)
