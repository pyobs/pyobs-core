"""Cleanup helpers for scripts that move a telescope and guide."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from pyobs.comm import Comm
from pyobs.interfaces import IAutoGuiding, IMotion, ITelescope
from pyobs.utils.enums import MotionStatus

log = logging.getLogger(__name__)

# stopping the telescope in one of these would abort a motion that somebody else started on purpose
_KEEP_MOTION = (MotionStatus.INITIALIZING, MotionStatus.PARKING, MotionStatus.PARKED)


async def cancel_track(track: asyncio.Future[Any]) -> None:
    """Cancels a telescope move that is still running and waits for it, so it cannot outlive its script."""
    if not track.done():
        track.cancel()
        await asyncio.wait([track])
    if not track.cancelled():
        # mark a failure as retrieved, whoever awaited the move has already seen it
        track.exception()


async def stop_guiding_and_telescope(comm: Comm, autoguider: str | None, telescope: str | None) -> None:
    """Stops auto-guiding and telescope. The telescope is stopped even if stopping the guider fails.

    Args:
        comm: Comm object to use.
        autoguider: Name of auto-guider to stop, or None.
        telescope: Name of telescope to stop, or None.
    """
    try:
        if autoguider is not None:
            log.info("Stopping auto-guiding...")
            async with comm.proxy(autoguider, IAutoGuiding) as guider:
                await guider.stop()

    finally:
        if telescope is not None:
            async with comm.proxy(telescope, ITelescope) as tel:
                state = tel.get_state(IMotion)
                if state is not None and state.status in _KEEP_MOTION:
                    log.info("Telescope is %s, not stopping it.", state.status.value)
                else:
                    log.info("Stopping telescope...")
                    await tel.stop_motion()


async def cleanup_after_failure(
    comm: Comm, track: asyncio.Future[Any] | None, autoguider: str | None, telescope: str | None
) -> None:
    """Cleanup for a script that failed or was cancelled. Errors are only logged, so that they don't replace
    the original exception.

    Args:
        comm: Comm object to use.
        track: Telescope move that may still be running, or None.
        autoguider: Name of auto-guider to stop, or None.
        telescope: Name of telescope to stop, or None.
    """
    try:
        if track is not None:
            await cancel_track(track)
        await stop_guiding_and_telescope(comm, autoguider, telescope)
    except Exception:
        log.exception("Cleanup after failed or cancelled script failed.")
