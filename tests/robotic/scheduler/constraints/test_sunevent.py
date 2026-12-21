from __future__ import annotations

import astropy.units as u
import numpy as np
import pytest
from astroplan import Observer
from astropy.coordinates import EarthLocation
from pydantic import ValidationError

from pyobs.robotic import Task
from pyobs.robotic.scheduler.constraints import SunEventConstraint
from pyobs.robotic.scheduler.dataprovider import DataProvider
from pyobs.utils.time import Time


def _setup(lat: float = -32.3758) -> tuple[DataProvider, Task]:
    observer = Observer(location=EarthLocation.from_geodetic(lon=20.8108 * u.deg, lat=lat * u.deg, height=1798 * u.m))
    return DataProvider(observer), Task(id=1, name="1", duration=100)


async def _allowed(constraint: SunEventConstraint, event: Time, hours: list[float]) -> list[bool]:
    data, task = _setup()
    return [await constraint(event + h * u.hour, task, data) for h in hours]


@pytest.fixture
def sunset() -> Time:
    event = _setup()[0].nearest_sunset(Time("2025-11-03T17:00:00"))
    assert event is not None
    return event


@pytest.fixture
def sunrise() -> Time:
    event = _setup()[0].nearest_sunrise(Time("2025-11-03T04:00:00"))
    assert event is not None
    return event


@pytest.mark.asyncio
async def test_before_sunset(sunset: Time) -> None:
    constraint = SunEventConstraint(event="sunset", start=-2.0, end=-1.75)
    assert await _allowed(constraint, sunset, [-2.1, -1.9, -1.7, 0.0, 1.9]) == [False, True, False, False, False]


@pytest.mark.asyncio
async def test_window_across_sunset(sunset: Time) -> None:
    constraint = SunEventConstraint(event="sunset", start=-0.5, end=0.5)
    assert await _allowed(constraint, sunset, [-0.6, -0.4, -0.01, 0.01, 0.4, 0.6]) == [
        False,
        True,
        True,
        True,
        True,
        False,
    ]


@pytest.mark.asyncio
async def test_around_sunrise(sunrise: Time) -> None:
    constraint = SunEventConstraint(event="sunrise", start=-0.5, end=1.0)
    assert await _allowed(constraint, sunrise, [-0.6, -0.4, -0.01, 0.01, 0.9, 1.1]) == [
        False,
        True,
        True,
        True,
        True,
        False,
    ]


@pytest.mark.asyncio
async def test_no_sunset_in_polar_day() -> None:
    data, task = _setup(lat=80.0)
    constraint = SunEventConstraint(event="sunset", start=-12.0, end=12.0)
    time = Time("2025-06-21T12:00:00")
    assert await constraint(time, task, data) is False
    assert constraint.to_astroplan().compute_constraint(time, data.observer, None).tolist() == [False]


def test_only_start_is_checked() -> None:
    assert SunEventConstraint.check_end is False
    assert SunEventConstraint.stricter_fields() == {}


def test_astroplan(sunset: Time) -> None:
    data, _ = _setup()
    constraint = SunEventConstraint(event="sunset", start=-2.0, end=-1.75)
    times = sunset + np.array([-2.1, -1.9, -1.7]) * u.hour
    assert constraint.to_astroplan().compute_constraint(times, data.observer, None).tolist() == [False, True, False]


def test_invalid_window() -> None:
    with pytest.raises(ValidationError):
        SunEventConstraint(start=-1.0, end=-2.0)
    with pytest.raises(ValidationError):
        SunEventConstraint(event="noon")  # type: ignore[arg-type]
