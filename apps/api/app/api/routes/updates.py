"""Updates of PBO (services/app_updates.py). Behind the session, like the rest:
the only account of PBO is its administrator."""

from typing import Any

from fastapi import APIRouter, status
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from app.api.dependencies import DbSession
from app.auth import CurrentUser
from app.services import app_updates

router = APIRouter(prefix="/system/updates", tags=["system"])


class UpdateRequest(BaseModel):
    # An operation runs: wait for its end instead of refusing.
    when_idle: bool = False


class IgnoreRequest(BaseModel):
    version: str = Field(min_length=1, max_length=128)


@router.get("")
def get_updates(db: DbSession, refresh: bool = False) -> dict[str, Any]:
    return app_updates.overview(db, refresh=refresh)


@router.post("", status_code=status.HTTP_202_ACCEPTED)
def request_update(payload: UpdateRequest, db: DbSession, username: CurrentUser) -> dict[str, Any]:
    app_updates.request(db, trigger="manual", username=username, when_idle=payload.when_idle)
    return app_updates.overview(db)


@router.post("/cancel")
def cancel_update(db: DbSession) -> dict[str, Any]:
    app_updates.cancel(db)
    return app_updates.overview(db)


@router.post("/ignore")
def ignore_version(payload: IgnoreRequest, db: DbSession) -> dict[str, Any]:
    app_updates.ignore(db, payload.version)
    return app_updates.overview(db)


@router.post("/seen")
def mark_seen(db: DbSession) -> dict[str, Any]:
    app_updates.mark_seen(db)
    return app_updates.overview(db)


@router.get("/log", response_class=PlainTextResponse)
def get_log() -> str:
    return app_updates.read_log()
