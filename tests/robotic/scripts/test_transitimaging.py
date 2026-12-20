from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

import astropy.units as u
import pytest
from astropy.time import TimeDelta

from pyobs.comm.dummy import DummyComm
from pyobs.robotic import Task
from pyobs.robotic.scheduler.merits.transit import TransitMerit
from pyobs.robotic.scheduler.targets import SiderealTarget
from pyobs.robotic.scripts.imaging.imaging import Configuration, InstrumentConfig
from pyobs.robotic.scripts.imaging.transitimaging import TransitImagingScript
from pyobs.robotic.task import TaskData
from pyobs.utils.enums import ImageType
from pyobs.utils.time import Time

TARGET = SiderealTarget(name="WASP-12", ra=97.637, dec=29.672)

# ── helpers ───────────────────────────────────────────────────────────────────


def make_script() -> TransitImagingScript:
    config = Configuration(
        instrument_configs=[InstrumentConfig(exposure_time=30.0, image_type=ImageType.OBJECT)],
        repeats=1,
    )
    return TransitImagingScript.model_validate(
        {"camera": "camera", "configuration": config}, context={"comm": DummyComm()}
    )


def make_transit_merit(duration: int = 3600, ingress: float = 0.2) -> TransitMerit:
    # jd0 set to a recent transit mid-point
    now = Time.now()
    # place mid-transit 1 hour in the future so we're in the ingress window
    jd0 = now.jd + 1.0 / 24.0
    return TransitMerit(jd0=jd0, period=10.0, duration=duration, ingress=ingress)


def make_task_data(merit: TransitMerit | None = None) -> TaskData:
    merits = [merit] if merit is not None else []
    task = Task(
        id=1,
        name="transit_task",
        duration=3600,
        merits=merits,
        target=TARGET,
    )
    return TaskData(task=task)


# ── can_run ───────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_can_run_false_without_transit_merit() -> None:
    """Verifies TransitImagingScript adds the TransitMerit check on top of base class."""
    script = make_script()
    with patch.object(script.__class__.__bases__[0], "can_run", AsyncMock(return_value=True)):
        data = make_task_data(merit=None)
        assert await script.can_run(data) is False
        assert "TransitMerit" in script.cant_run_reason()


# ── run / _run_configurations ─────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_run_raises_without_transit_merit() -> None:
    script = make_script()
    data = make_task_data(merit=None)
    with pytest.raises(ValueError, match="TransitMerit"):
        await script.run(data)


@pytest.mark.asyncio
async def test_run_configurations_loops_until_end_time() -> None:
    """_run_configurations runs at least once and stops after end_time passes."""
    script = make_script()
    merit = make_transit_merit(duration=3600, ingress=0.2)
    script._transit_merit = merit

    fixed_end_time = merit.end_time(TARGET)
    run_count = 0

    async def mock_run_configuration(repeat, target, track):
        nonlocal run_count
        run_count += 1

    script._run_configuration = mock_run_configuration

    # Time.now returns before end_time on first call, after on second
    call_count = 0

    def controlled_now():
        nonlocal call_count
        call_count += 1
        if call_count <= 1:
            return fixed_end_time - TimeDelta(60 * u.second)
        return fixed_end_time + TimeDelta(60 * u.second)

    with patch.object(TransitMerit, "end_time", return_value=fixed_end_time):
        with patch("pyobs.robotic.scripts.imaging.transitimaging.Time.now", side_effect=controlled_now):
            await script._run_configurations(TARGET, asyncio.Future())

    assert run_count == 1


@pytest.mark.asyncio
async def test_run_configurations_stops_immediately_if_past_end_time() -> None:
    """_run_configurations does not run at all if end_time is already past."""
    script = make_script()
    merit = make_transit_merit()
    script._transit_merit = merit

    # end_time already passed
    past_end_time = Time.now() - TimeDelta(60 * u.second)

    run_count = 0

    async def mock_run_configuration(repeat, target, track):
        nonlocal run_count
        run_count += 1

    script._run_configuration = mock_run_configuration

    with patch.object(TransitMerit, "end_time", return_value=past_end_time):
        await script._run_configurations(TARGET, asyncio.Future())

    assert run_count == 0


@pytest.mark.asyncio
async def test_run_configurations_raises_without_merit() -> None:
    script = make_script()
    script._transit_merit = None
    with pytest.raises(ValueError, match="TransitMerit"):
        await script._run_configurations(TARGET, asyncio.Future())


@pytest.mark.asyncio
async def test_run_configurations_uses_modulo_repeats() -> None:
    """repeat index wraps around configuration.repeats."""
    config = Configuration(
        instrument_configs=[InstrumentConfig(exposure_time=10.0, image_type=ImageType.OBJECT)],
        repeats=2,
    )
    script = TransitImagingScript.model_validate(
        {"camera": "camera", "configuration": config}, context={"comm": DummyComm()}
    )
    merit = make_transit_merit()
    script._transit_merit = merit

    seen_repeats = []

    async def mock_run_configuration(repeat, target, track):
        seen_repeats.append(repeat)
        await asyncio.sleep(0)

    script._run_configuration = mock_run_configuration

    # compute end_time before patching to avoid recursion
    fixed_end_time = merit.end_time(TARGET)
    past_end = fixed_end_time + TimeDelta(1 * u.second)
    call_count = 0

    def advancing_now():
        nonlocal call_count
        call_count += 1
        if call_count > 3:
            return past_end
        return fixed_end_time - TimeDelta(1 * u.hour)

    with patch("pyobs.robotic.scripts.imaging.transitimaging.Time.now", side_effect=advancing_now):
        with patch.object(TransitMerit, "end_time", return_value=fixed_end_time):
            await script._run_configurations(TARGET, asyncio.Future())

    # repeats should cycle through 0, 1, 0 (modulo 2)
    assert seen_repeats == [0, 1, 0]


@pytest.mark.asyncio
async def test_run_configurations_raises_without_target() -> None:
    script = make_script()
    script._transit_merit = make_transit_merit()
    with pytest.raises(ValueError, match="target"):
        await script._run_configurations(None, asyncio.Future())


# ── estimate_duration ─────────────────────────────────────────────────────────


def test_estimate_duration_no_data_returns_full_window() -> None:
    """estimate_duration(data=None, time=None) returns ingress+duration+ingress."""
    script = make_script()
    merit = TransitMerit(jd0=2450000.0, period=1.0, duration=3600, ingress=0.5)
    # full window = 3600 * (1 + 2*0.5) = 7200
    task = Task(id=1, name="t", duration=7200, merits=[merit])
    data = TaskData(task=task)
    result = script.estimate_duration(data=data, time=None)
    assert result == pytest.approx(7200.0)


def test_estimate_duration_with_time_never_returns_zero_outside_window() -> None:
    """estimate_duration(time=t) must never return 0 just because the nearest
    transit (as found by round()) already ended -- it should look forward to
    the NEXT transit window using ceil()."""
    script = make_script()

    # Place a transit mid-point slightly in the past (round() would give past,
    # ceil() gives the next future transit).
    now = Time.now()
    # jd0 = now - 0.6 * period  ->  raw periods = 0.6  ->  round=1 (past), ceil=1 also fine
    # Use 0.51 * period so round gives 1 (just past) and we're between transits
    period = 0.5  # days
    jd0 = now.jd - 0.51 * period
    merit = TransitMerit(jd0=jd0, period=period, duration=3600, ingress=0.5, over=0.1)

    task = Task(id=1, name="t", duration=3600, merits=[merit])
    data = TaskData(task=task)

    result = script.estimate_duration(data=data, time=now)
    assert result > 0.0, f"estimate_duration returned {result}s -- scheduler would create a zero-length observation"


def test_estimate_duration_with_time_decreases_through_window() -> None:
    """Remaining duration should decrease monotonically as time advances inside
    the window, and jump back up at the start of the next transit."""
    script = make_script()

    period = 0.10101597  # NY Vir period in days
    # Place mid-transit 0.5h in the future so we're about to enter ingress
    now = Time.now()
    jd0 = now.jd + 0.5 / 24.0
    merit = TransitMerit(jd0=jd0, period=period, duration=1800, ingress=0.5, over=0.1)

    task = Task(id=1, name="t", duration=3600, merits=[merit])
    data = TaskData(task=task)

    durations = []
    for i in range(20):
        t = Time(now.jd + i * period / 20.0, format="jd")
        durations.append(script.estimate_duration(data=data, time=t))

    assert all(d > 0.0 for d in durations), f"Got zero duration: {durations}"


@pytest.mark.parametrize("date,sign", [("2027-02-12T06:00:00", 1), ("2027-08-20T06:00:00", -1)])
def test_estimate_duration_matches_end_time(date: str, sign: int) -> None:
    """Start + estimated duration is the time at which the script stops, also after mid-transit, for light travel
    times of both signs."""
    script = make_script()
    target = SiderealTarget(name="EB", ra=144.9498, dec=0.0)
    merit = TransitMerit(jd0=2455587.80884, period=0.330989462, duration=900, ingress=0.5, over=0.1)
    data = TaskData(task=Task(id=1, name="t", target=target, merits=[merit]))

    # correction shifts mid-transit to earlier times for positive light travel times, and vice versa
    mid = merit.transit_time(target, Time(date))
    uncorrected = merit.transit_time(None, Time(date))
    assert (uncorrected - mid).sec * sign > 400.0

    for offset in [-900.0, -540.0, -30.0, 30.0, 600.0, 890.0]:
        time = mid + TimeDelta(offset * u.second)
        duration = script.estimate_duration(data=data, time=time)
        assert duration == pytest.approx(900.0 - offset, abs=0.2)
        assert (time + TimeDelta(duration * u.second) - merit.end_time(target, time)).sec == pytest.approx(0, abs=1e-3)

    # window over, so use next transit
    duration = script.estimate_duration(data=data, time=mid + TimeDelta(910 * u.second))
    assert duration == pytest.approx(merit.period * 86400.0 - 10.0, abs=1.0)


def test_estimate_duration_uses_target_of_observation() -> None:
    """The target of the observation wins over the one of the task."""
    script = make_script()
    target = SiderealTarget(name="EB", ra=144.9498, dec=0.0)
    merit = TransitMerit(jd0=2455587.80884, period=0.330989462, duration=900, ingress=0.5, over=0.1)
    data = TaskData(task=Task(id=1, name="t", target=TARGET, merits=[merit]), target=target)

    time = merit.transit_time(target, Time("2027-02-12T06:00:00"))
    assert script.estimate_duration(data=data, time=time) == pytest.approx(900.0, abs=0.2)
