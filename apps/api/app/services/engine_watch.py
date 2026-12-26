"""The background watch of the backup engine (disks in use, unfinished work): one
at a time, of the engine of this installation.

The first-run wizard may choose, or change, the backup mode while PBO runs.
`switch()` stops the watch of the former mode, waits until its last pass is over,
lets the caller write the new mode, then starts the watch of the new one: the two
never run together, and PBO does not have to restart. Everything else asks
`get_engine()` each time and follows by itself.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy.orm import Session

from app.services.engines import BackupModeNotAvailable, get_engine

logger = logging.getLogger(__name__)

_loop: asyncio.AbstractEventLoop | None = None
_factory: Callable[[], Session] | None = None
_task: asyncio.Task | None = None


async def in_thread(call: Callable[..., Any], *args: Any) -> Any:
    """`asyncio.to_thread`, except that a cancelled watch waits for the pass being
    done: its thread cannot be interrupted, and would go on after the switch."""
    work = asyncio.ensure_future(asyncio.to_thread(call, *args))
    try:
        return await asyncio.shield(work)
    except asyncio.CancelledError:
        await asyncio.wait({work})
        if not work.cancelled():
            work.exception()  # read, so that asyncio does not report it
        raise


async def start(session_factory: Callable[[], Session]) -> None:
    """With the app. Without a mode yet, nothing is watched."""
    global _loop, _factory
    _loop, _factory = asyncio.get_running_loop(), session_factory
    await _start()


async def _start() -> None:
    global _task
    assert _factory is not None
    try:
        engine = get_engine()
    except BackupModeNotAvailable as exc:
        logger.info("%s No disk is watched.", exc.message)
        return
    _task = asyncio.create_task(engine.watch(_factory))


async def _stop() -> None:
    global _task
    task, _task = _task, None
    if task is not None:
        task.cancel()
        await asyncio.wait({task})


def cancel() -> None:
    """The app stops."""
    global _loop, _task
    if _task is not None:
        _task.cancel()
    _loop = _task = None


@contextmanager
def switch() -> Iterator[None]:
    """Around the change of mode, from the thread of a request. Whatever happens
    inside, the watch of the mode stored at the end is started."""
    loop = _loop
    if loop is None:  # the app is not started (tests)
        yield
        return
    asyncio.run_coroutine_threadsafe(_stop(), loop).result()
    try:
        yield
    finally:
        asyncio.run_coroutine_threadsafe(_start(), loop).result()
