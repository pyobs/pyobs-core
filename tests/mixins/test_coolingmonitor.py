"""Tests for CoolingMonitorMixin, using DummyCamera as the adopting module. Ticks are driven directly so that no
timing is involved, except for the one test of the loop."""

from __future__ import annotations

import asyncio
import logging
from typing import Any
from unittest.mock import AsyncMock

import pytest

from pyobs.mixins import CoolingMonitorMixin
from pyobs.modules.camera.dummycamera import DummyCamera
from pyobs.object import Object
from pyobs.utils.coolingmonitor import CoolingReading
from pyobs.utils.publisher import Publisher

LOGGER = "pyobs.mixins.coolingmonitor"


class ListPublisher(Publisher):
    """Keeps the points, or fails."""

    def __init__(self, **kwargs: Any) -> None:
        Publisher.__init__(self, **kwargs)
        self.points: list[dict[str, Any]] = []
        self.fail = False

    async def __call__(self, **kwargs: Any) -> None:
        if self.fail:
            raise OSError("server is gone")
        self.points.append(kwargs)


def make_camera(**kwargs: Any) -> DummyCamera:
    camera = DummyCamera(readout_time=0, **{"cooling_alert_after": 0, **kwargs})
    camera.comm.set_state = AsyncMock()  # type: ignore[method-assign]
    return camera


def set_cooling(camera: DummyCamera, temperature: float = -10.0, power: int = 70) -> None:
    camera._cooling = camera._cooling._replace(temperatures={"CCD": temperature, "Back": 3.0}, power=power)


def has_monitor(camera: DummyCamera) -> bool:
    return any(task._func == camera._cooling_monitor_loop for task, _ in camera._background_tasks)


@pytest.mark.asyncio
async def test_logs_warning_and_error(caplog: pytest.LogCaptureFixture) -> None:
    camera = make_camera()
    set_cooling(camera, temperature=-7.0, power=100)
    with caplog.at_level(logging.INFO, LOGGER):
        await camera._cooling_monitor_tick()
        await camera._cooling_monitor_tick()
    records = [r for r in caplog.records if r.name == LOGGER]
    assert [r.levelno for r in records] == [logging.WARNING, logging.ERROR]
    assert "-7.0°C instead of -10.0°C" in records[1].getMessage()


@pytest.mark.asyncio
async def test_quiet_during_ramp(caplog: pytest.LogCaptureFixture) -> None:
    camera = make_camera(cooling_rate_cool=2.0, cooling_rate_warm=1.0)
    set_cooling(camera, temperature=-7.0, power=100)
    await camera.set_cooling(True, -30.0)
    assert camera.cooling_ramping
    with caplog.at_level(logging.INFO, LOGGER):
        await camera._cooling_monitor_tick()
    assert [r for r in caplog.records if r.name == LOGGER] == []


@pytest.mark.asyncio
async def test_quiet_during_warm_up_on_close(caplog: pytest.LogCaptureFixture) -> None:
    camera = make_camera(cooling_rate_cool=2.0, cooling_rate_warm=1.0)
    set_cooling(camera, temperature=-7.0, power=100)

    async def warm_up(_: float) -> None:
        ticks.append(camera.cooling_ramping)
        await camera._cooling_monitor_tick()

    ticks: list[bool] = []
    camera._cooling_warm_up = AsyncMock(side_effect=warm_up)  # type: ignore[method-assign]
    with caplog.at_level(logging.INFO, LOGGER):
        await camera.close()
    assert ticks == [True]
    assert [r for r in caplog.records if r.name == LOGGER] == []


@pytest.mark.asyncio
async def test_failed_reading_is_skipped(caplog: pytest.LogCaptureFixture) -> None:
    publisher = ListPublisher()
    camera = make_camera(cooling_publisher=publisher)
    camera._get_sensor_temperature = AsyncMock(side_effect=ValueError("no camera"))  # type: ignore[method-assign]
    with caplog.at_level(logging.INFO, LOGGER):
        await camera._cooling_monitor_tick()
    assert [r for r in caplog.records if r.name == LOGGER] == []
    assert publisher.points == []


@pytest.mark.asyncio
async def test_publishes_readings() -> None:
    publisher = ListPublisher()
    camera = make_camera(cooling_publisher=publisher)
    set_cooling(camera)
    await camera._cooling_monitor_tick()
    (point,) = publisher.points
    assert isinstance(point.pop("time"), str)
    assert point == {"enabled": True, "ramping": False, "setpoint": -10.0, "power": 70, "temperature": -10.0}


@pytest.mark.asyncio
async def test_publishes_extra_values() -> None:
    publisher = ListPublisher()
    camera = make_camera(cooling_publisher=publisher)
    reading = CoolingReading(enabled=True, temperature=-10.0, extra={"base_temperature": 24.0, "fan": True})
    camera._read_cooling = AsyncMock(return_value=reading)  # type: ignore[method-assign]
    await camera._cooling_monitor_tick()
    assert publisher.points[0]["base_temperature"] == 24.0
    assert publisher.points[0]["fan"] is True


@pytest.mark.asyncio
async def test_failing_publisher_is_reported_once(caplog: pytest.LogCaptureFixture) -> None:
    publisher = ListPublisher()
    camera = make_camera(cooling_publisher=publisher)
    set_cooling(camera)
    with caplog.at_level(logging.INFO, LOGGER):
        publisher.fail = True
        await camera._cooling_monitor_tick()
        await camera._cooling_monitor_tick()
        publisher.fail = False
        await camera._cooling_monitor_tick()
        await camera._cooling_monitor_tick()
    records = [r for r in caplog.records if r.name == LOGGER]
    assert [r.levelno for r in records] == [logging.WARNING, logging.INFO]
    assert len(publisher.points) == 2


def test_no_task_if_everything_is_off() -> None:
    off: dict[str, Any] = {"cooling_max_power": None, "cooling_max_deviation": None}
    assert has_monitor(make_camera())
    assert not has_monitor(make_camera(**off))
    assert has_monitor(make_camera(**off, cooling_publisher=ListPublisher()))


def test_publisher_from_config() -> None:
    camera = make_camera(cooling_publisher={"class": "pyobs.utils.publisher.LogPublisher"})
    assert camera._cooling_publisher in camera._child_objects


def test_invalid_interval() -> None:
    with pytest.raises(ValueError):
        make_camera(cooling_monitor_interval=0)


@pytest.mark.asyncio
async def test_loop_without_ramp_mixin() -> None:
    """A driver that has no ramp only implements _read_cooling()."""

    class Camera(CoolingMonitorMixin, Object):
        async def _read_cooling(self) -> CoolingReading:
            return CoolingReading(enabled=True, temperature=-10.0)

    publisher = ListPublisher()
    camera = Camera(cooling_publisher=publisher, cooling_monitor_interval=0.01)
    await camera.open()
    try:
        async with asyncio.timeout(5):
            while len(publisher.points) < 2:
                await asyncio.sleep(0.01)
    finally:
        await camera.close()
    assert publisher.points[0]["ramping"] is False
