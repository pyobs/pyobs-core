"""Guiding and telescope must be stopped after imaging scripts, also if they fail or are cancelled (#1166)."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from pyobs.interfaces import IAutoGuiding, ITelescope, MotionState
from pyobs.robotic.scripts.imaging.imaging import ImagingScript
from pyobs.robotic.storage.lco.scripts.default import LcoDefaultScript
from pyobs.utils.enums import ImageType, MotionStatus
from pyobs.utils.parallel import Future
from tests.helpers import make_proxy_cm


def make_comm(status: MotionStatus | None = MotionStatus.TRACKING) -> tuple[MagicMock, MagicMock, MagicMock]:
    guider = MagicMock()
    guider.start = AsyncMock()
    guider.stop = AsyncMock()
    telescope = MagicMock()
    telescope.stop_motion = AsyncMock()
    telescope.get_state = MagicMock(return_value=None if status is None else MotionState(status=status))

    comm = MagicMock()
    proxies: dict[Any, MagicMock] = {IAutoGuiding: guider, ITelescope: telescope}
    comm.proxy = MagicMock(side_effect=lambda name, interface: make_proxy_cm(proxies[interface]))
    return comm, guider, telescope


def make_script(comm: MagicMock) -> ImagingScript:
    return ImagingScript.model_validate(
        {
            "camera": "camera",
            "telescope": "telescope",
            "autoguider": "autoguider",
            "configuration": {"acquisition_config": {"enabled": False}},
        },
        context={"comm": comm},
    )


def patch_steps(script: ImagingScript, track: Any, observe: Any) -> None:
    object.__setattr__(script, "_track_target", AsyncMock(return_value=(track, None)))
    object.__setattr__(script, "_run_configurations", observe)


@pytest.mark.asyncio
async def test_stops_after_success() -> None:
    comm, guider, telescope = make_comm()
    script = make_script(comm)
    patch_steps(script, Future(empty=True), AsyncMock())

    await script.run(None)

    guider.stop.assert_awaited_once()
    telescope.stop_motion.assert_awaited_once()


@pytest.mark.asyncio
async def test_stops_after_failed_exposure() -> None:
    comm, guider, telescope = make_comm()
    script = make_script(comm)
    patch_steps(script, Future(empty=True), AsyncMock(side_effect=ValueError("exposure failed")))

    with pytest.raises(ValueError, match="exposure failed"):
        await script.run(None)

    guider.stop.assert_awaited_once()
    telescope.stop_motion.assert_awaited_once()


@pytest.mark.asyncio
async def test_stops_after_cancel() -> None:
    comm, guider, telescope = make_comm()
    script = make_script(comm)
    started = asyncio.Event()

    async def observe(*args: Any) -> None:
        started.set()
        await asyncio.sleep(60)

    patch_steps(script, Future(empty=True), observe)
    task = asyncio.create_task(script.run(None))
    await started.wait()
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    guider.stop.assert_awaited_once()
    telescope.stop_motion.assert_awaited_once()


@pytest.mark.asyncio
async def test_running_move_is_cancelled_before_stop() -> None:
    comm, _, telescope = make_comm()
    script = make_script(comm)
    track = asyncio.create_task(asyncio.sleep(60))
    done_at_stop: list[bool] = []
    telescope.stop_motion.side_effect = lambda: done_at_stop.append(track.done())
    patch_steps(script, track, AsyncMock())
    object.__setattr__(script, "_start_guiding", AsyncMock(side_effect=ValueError("no guiding")))

    with pytest.raises(ValueError, match="no guiding"):
        await script.run(None)

    assert track.cancelled()
    assert done_at_stop == [True]


@pytest.mark.asyncio
async def test_failing_guider_stop_still_stops_telescope() -> None:
    comm, guider, telescope = make_comm()
    guider.stop.side_effect = RuntimeError("guider gone")
    script = make_script(comm)
    patch_steps(script, Future(empty=True), AsyncMock())

    with pytest.raises(RuntimeError, match="guider gone"):
        await script.run(None)

    telescope.stop_motion.assert_awaited_once()


@pytest.mark.asyncio
async def test_cleanup_error_does_not_replace_original_error() -> None:
    comm, _, telescope = make_comm()
    telescope.stop_motion.side_effect = RuntimeError("telescope gone")
    script = make_script(comm)
    patch_steps(script, Future(empty=True), AsyncMock(side_effect=ValueError("exposure failed")))

    with pytest.raises(ValueError, match="exposure failed"):
        await script.run(None)


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [MotionStatus.INITIALIZING, MotionStatus.PARKING, MotionStatus.PARKED])
async def test_does_not_interrupt_park_or_init(status: MotionStatus) -> None:
    comm, guider, telescope = make_comm(status)
    script = make_script(comm)
    patch_steps(script, Future(empty=True), AsyncMock(side_effect=ValueError("exposure failed")))

    with pytest.raises(ValueError):
        await script.run(None)

    guider.stop.assert_awaited_once()
    telescope.stop_motion.assert_not_awaited()


@pytest.mark.asyncio
async def test_stops_telescope_without_known_state() -> None:
    comm, _, telescope = make_comm(None)
    script = make_script(comm)
    patch_steps(script, Future(empty=True), AsyncMock())

    await script.run(None)

    telescope.stop_motion.assert_awaited_once()


@pytest.mark.asyncio
async def test_lco_default_script_stops_after_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    comm, guider, telescope = make_comm()
    telescope.move_radec = AsyncMock()
    comm.proxy.side_effect = lambda name, interface: make_proxy_cm(guider if interface is IAutoGuiding else telescope)
    script = LcoDefaultScript.model_construct(camera="camera", telescope="telescope", autoguider="autoguider")
    request = MagicMock()
    request.configurations[0].type = "EXPOSE"
    request.configurations[0].guiding_config.mode = "ON"
    object.__setattr__(script, "request", request)
    monkeypatch.setattr(LcoDefaultScript, "comm", comm, raising=False)
    monkeypatch.setattr(LcoDefaultScript, "_observe", AsyncMock(side_effect=ValueError("exposure failed")))
    assert script._image_type == ImageType.OBJECT

    with pytest.raises(ValueError, match="exposure failed"):
        await script.run(None)

    guider.stop.assert_awaited_once()
    telescope.stop_motion.assert_awaited_once()
