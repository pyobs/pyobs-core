from __future__ import annotations

import astropy.units as u
import pytest
from astroplan import Observer
from astropy.coordinates import EarthLocation
from astropy.time import TimeDelta
from pydantic import ValidationError

from pyobs.robotic import Observation, Task
from pyobs.robotic.scheduler.dataprovider import DataProvider
from pyobs.robotic.scheduler.merits import IntervalMerit
from pyobs.robotic.scheduler.observationarchiveevolution import ObservationArchiveEvolution
from pyobs.utils.time import Time

START = Time("2026-12-21T06:00:00")


async def make_data(task: Task, days: list[float]) -> DataProvider:
    """Data provider with completed observations of the task, at the given days after START."""
    observer = Observer(
        location=EarthLocation.from_geodetic(lon=20.8108 * u.deg, lat=-32.3758 * u.deg, height=1798 * u.m)
    )
    archive = ObservationArchiveEvolution(observer)
    data = DataProvider(observer, archive)
    for day in days:
        start = START + TimeDelta(day * u.day)
        obs = Observation(task=task, start=start, end=start + TimeDelta(5.0 * u.minute))
        await archive.evolve(obs, data.night(start))
    return data


@pytest.mark.asyncio
async def test_default_pauses_after_every_observation() -> None:
    merit = IntervalMerit(interval=7, unit="d")
    task = Task(id=1, name="1", duration=100)

    assert merit.count == 1
    assert await merit(START, task, await make_data(task, [])) == 1.0

    data = await make_data(task, [0.0])
    assert await merit(START + TimeDelta(1 * u.day), task, data) == 0.0
    assert await merit(START + TimeDelta(6.9 * u.day), task, data) == 0.0
    assert await merit(START + TimeDelta(7.1 * u.day), task, data) == 1.0


@pytest.mark.parametrize(
    "window,observed,free,blocked",
    [
        # not enough observations
        (None, [0], [0.5, 1, 6], []),
        (None, [0, 1], [1.5, 2, 6], []),
        # full pause after third observation
        (None, [0, 1, 2], [9.1, 20], [2.5, 7.1, 8.9]),
        # order of observations does not matter
        (None, [2, 0, 1], [9.1], [7.1, 8.9]),
        # window defaults to interval, so these do not count together...
        (None, [0, 4, 8], [8.5, 10], []),
        # ...but the last two count together with the next one
        (None, [0, 4, 8, 10], [17.1], [10.5, 16.9]),
        # longer and shorter windows
        (14, [0, 4, 8], [15.1], [8.5, 14.9]),
        (1, [0, 1, 2], [2.5], []),
        # after a pause, it takes three new observations, even if the window still contains the old ones
        (30, [0, 1, 2, 10], [10.5], []),
        (30, [0, 1, 2, 10, 11], [11.5], []),
        (30, [0, 1, 2, 10, 11, 12], [19.1], [12.5, 18.9]),
    ],
)
@pytest.mark.asyncio
async def test_count(window: float | None, observed: list[float], free: list[float], blocked: list[float]) -> None:
    """Pause of 7 days after three observations, all times in days."""
    merit = IntervalMerit(interval=7, unit="d", count=3, window=window)
    task = Task(id=1, name="1", duration=100)
    data = await make_data(task, observed)

    for day in free:
        assert await merit(START + TimeDelta(day * u.day), task, data) == 1.0, day
    for day in blocked:
        assert await merit(START + TimeDelta(day * u.day), task, data) == 0.0, day


@pytest.mark.asyncio
async def test_window_has_no_effect_for_single_observation() -> None:
    merit = IntervalMerit(interval=7, unit="d", window=0)
    task = Task(id=1, name="1", duration=100)
    data = await make_data(task, [0.0, 3.0])

    assert await merit(START + TimeDelta(9.9 * u.day), task, data) == 0.0
    assert await merit(START + TimeDelta(10.1 * u.day), task, data) == 1.0


@pytest.mark.parametrize("params", [{"count": 0}, {"count": -1}, {"count": 1.5}, {"window": -1}])
def test_invalid_parameters(params: dict[str, float]) -> None:
    with pytest.raises(ValidationError):
        IntervalMerit.model_validate({"interval": 7, "unit": "d", **params})
