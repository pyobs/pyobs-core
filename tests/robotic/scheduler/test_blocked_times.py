"""Schedulers must keep blocked times free."""

from __future__ import annotations

from typing import Any

import astropy.units as u
import pytest
from astroplan import Observer
from astropy.coordinates import EarthLocation
from astropy.time import TimeDelta

from pyobs.robotic import Task
from pyobs.robotic.scheduler.astroplanscheduler import AstroplanScheduler
from pyobs.robotic.scheduler.merits import ConstantMerit, PerNightMerit
from pyobs.robotic.scheduler.ondemandscheduler import OnDemandScheduler
from pyobs.robotic.scheduler.targets import SiderealTarget
from pyobs.robotic.storage.memory import MemoryObservationArchive
from pyobs.utils.time import Time

OBSERVER = Observer(location=EarthLocation.from_geodetic(lon=20.8108 * u.deg, lat=-32.3758 * u.deg, height=1798 * u.m))
START = Time("2025-11-03T22:00:00", scale="utc")
TARGET = SiderealTarget(name="Betelgeuse", ra=83.82, dec=7.41)


def at(minutes: float) -> Time:
    return START + TimeDelta(minutes * u.minute)


def minutes(time: Time) -> float:
    return round(float((time - START).to_value("minute")), 1)


async def run(tasks: list[Task], blocked: list[tuple[Time, Time]], end: float = 120) -> list[Any]:
    scheduler = OnDemandScheduler(observer=OBSERVER, observation_archive=MemoryObservationArchive())
    result = [obs async for obs in scheduler.schedule(tasks, [], START, at(end), blocked=blocked)]
    return sorted((minutes(o.start), minutes(o.end), o.task_id) for o in result)


def make_task(id: str, duration: float, priority: float, merits: list[Any] | None = None) -> Task:
    return Task(id=id, duration=duration * 60, priority=priority, target=TARGET, merits=merits or [ConstantMerit()])


@pytest.mark.asyncio
async def test_ondemand_fills_the_gap_and_continues_right_afterwards() -> None:
    tasks = [make_task("long", 30, 10), make_task("short", 10, 1)]
    # 47 is not on the 5 minute grid of the scheduler
    result = await run(tasks, [(at(20), at(47))], end=77)
    assert result == [(0, 10, "short"), (10, 20, "short"), (47, 77, "long")]


@pytest.mark.asyncio
async def test_ondemand_short_blocked_time_within_long_task() -> None:
    result = await run([make_task("long", 30, 10)], [(at(12), at(14))], end=60)
    assert result == [(15, 45, "long")]  # next step of the 5 minute grid


@pytest.mark.asyncio
async def test_ondemand_keeps_history_over_blocked_time() -> None:
    result = await run([make_task("once", 10, 1, [PerNightMerit(count=1)])], [(at(15), at(30))])
    assert result == [(0, 10, "once")]


@pytest.mark.asyncio
async def test_ondemand_overlapping_and_complete_blocks() -> None:
    tasks = [make_task("a", 10, 1)]
    assert await run(tasks, [(at(-10), at(20)), (at(10), at(40))], end=50) == [(40, 50, "a")]
    assert await run(tasks, [(at(-10), at(500))]) == []


@pytest.mark.asyncio
async def test_astroplan_keeps_blocked_time_free() -> None:
    scheduler = AstroplanScheduler(observer=OBSERVER)
    tasks = [make_task(str(i), 20, 1) for i in range(5)]

    async def schedule(**kwargs: Any) -> list[Any]:
        return [obs async for obs in scheduler.schedule(tasks, [], START, at(120), **kwargs)]

    blocked = (at(30), at(65))
    assert any(o.start < blocked[1] and o.end > blocked[0] for o in await schedule())
    result = await schedule(blocked=[blocked])
    assert result
    assert not any(o.start < blocked[1] and o.end > blocked[0] for o in result)
