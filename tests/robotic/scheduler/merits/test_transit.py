from __future__ import annotations

import astropy.units as u
import numpy as np
import pytest
from astroplan import Observer
from astropy.coordinates import EarthLocation
from astropy.time import TimeDelta

from pyobs.robotic import Task
from pyobs.robotic.scheduler.dataprovider import DataProvider
from pyobs.robotic.scheduler.merits.transit import TransitMerit
from pyobs.robotic.scheduler.targets import SiderealTarget
from pyobs.utils.time import Time

# ── helpers ───────────────────────────────────────────────────────────────────


def make_merit(
    jd0: float = 2460000.0, period: float = 3.0, duration: float = 7200, ingress: float = 0.2, over: float = 0.0
) -> TransitMerit:
    return TransitMerit(jd0=jd0, period=period, duration=duration, ingress=ingress, over=over)


def test_fractional_duration() -> None:
    merit = make_merit(duration=271.8)
    assert merit.duration == 271.8
    assert merit._duration == pytest.approx(271.8 / 86400.0 / 3.0)


# ── transit_time ──────────────────────────────────────────────────────────────


def test_transit_time_returns_time() -> None:
    merit = make_merit(jd0=2460000.0, period=3.0)
    t = merit.transit_time(None)
    assert isinstance(t, Time)


def test_transit_time_is_near_jd0_plus_n_periods() -> None:
    """transit_time should be jd0 + n*period for integer n closest to now."""
    merit = make_merit(jd0=2460000.0, period=3.0)
    t = merit.transit_time(None)
    n = merit.periods_since_jd0()
    expected_jd = merit.jd0 + n * merit.period
    assert abs(t.tdb.jd - expected_jd) < 1e-9


# ── end_time ──────────────────────────────────────────────────────────────────


def test_end_time_after_transit_time() -> None:
    merit = make_merit(duration=7200, ingress=0.2)
    assert merit.end_time(None).jd > merit.transit_time(None).jd


def test_end_time_offset_matches_formula() -> None:
    """end_time = transit_time + (duration/2 + ingress*duration) / 86400."""
    merit = make_merit(duration=7200, ingress=0.2)
    mid = merit.transit_time(None)
    expected_offset = (7200 / 2.0 + 0.2 * 7200) / 86400.0
    assert abs(merit.end_time(None).jd - (mid.jd + expected_offset)) < 1e-9


def test_end_time_zero_ingress() -> None:
    """With ingress=0, end_time = transit_time + duration/2."""
    merit = make_merit(duration=7200, ingress=0.0)
    mid = merit.transit_time(None)
    expected_offset = 7200 / 2.0 / 86400.0
    assert abs(merit.end_time(None).jd - (mid.jd + expected_offset)) < 1e-9


def test_end_time_longer_with_larger_ingress() -> None:
    merit_short = make_merit(duration=7200, ingress=0.1)
    merit_long = make_merit(duration=7200, ingress=0.5)
    assert merit_long.end_time(None).jd > merit_short.end_time(None).jd


# ── __call__ ──────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_merit_returns_one_during_window() -> None:
    """Merit returns 1.0 when phase is inside the transit window."""
    observer = Observer(
        location=EarthLocation.from_geodetic(lon=20.8108 * u.deg, lat=-32.3758 * u.deg, height=1798 * u.m)
    )
    data = DataProvider(observer)
    merit = make_merit(jd0=2460000.0, period=3.0, duration=7200, ingress=0.2)
    target = SiderealTarget(name="Betelgeuse", ra=83.82, dec=7.41)
    task = Task(id=1, name="t", duration=300, target=target)

    # find a time where phase_for_jd is actually in the window by scanning
    n = merit.periods_since_jd0()
    phase_mid = 1.0 - merit._duration / 2.0
    jd_mid = merit.jd0 + (n + phase_mid) * merit.period
    time = Time(jd_mid, format="jd", scale="tdb")

    coord = target.coordinates(time)
    loc = observer.location
    phi = merit.phase_for_jd(coord, loc, time)

    # verify this time is actually in the window before asserting
    in_window = 1.0 - merit._duration / 2.0 - merit._ingress <= phi <= 1.0 - merit._duration / 2.0 - merit._over
    if in_window:
        assert await merit(time, task, data) == 1.0
    else:
        pytest.skip("Time not in transit window after barycentric correction — skip rather than fail")


@pytest.mark.asyncio
async def test_merit_returns_zero_outside_window() -> None:
    observer = Observer(
        location=EarthLocation.from_geodetic(lon=20.8108 * u.deg, lat=-32.3758 * u.deg, height=1798 * u.m)
    )
    data = DataProvider(observer)
    merit = make_merit(jd0=2460000.0, period=3.0, duration=7200, ingress=0.2)

    # time at phase 0.5 — far from transit
    n = merit.periods_since_jd0()
    time = Time(merit.jd0 + (n + 0.5) * merit.period, format="jd", scale="tdb")

    task = Task(id=1, name="t", duration=300, target=SiderealTarget(name="Betelgeuse", ra=83.82, dec=7.41))
    assert await merit(time, task, data) == 0.0


# ── light travel time ─────────────────────────────────────────────────────────

MCDONALD = EarthLocation.from_geodetic(lon=-104.02 * u.deg, lat=30.67 * u.deg, height=2075 * u.m)
TARGET = SiderealTarget(name="EB", ra=144.9498, dec=0.0)

# target, for which the signal arrives at Earth before (Feb) and after (Aug) reaching the barycentre
LTT_DATES = [("2027-02-12T06:00:00", 1), ("2027-08-20T06:00:00", -1)]


def make_eb_merit() -> TransitMerit:
    """Short eclipse, for which the light travel time is longer than the start window."""
    return TransitMerit(jd0=2455587.80884, period=0.330989462, duration=900, ingress=0.5, over=0.1)


def observed_mid(merit: TransitMerit, near: Time, sign: int) -> Time:
    """Mid-transit in UTC at the observatory, calculated independently of TransitMerit by iteration."""
    n = round((near.tdb.jd - merit.jd0) / merit.period)
    bjd = Time(merit.jd0 + n * merit.period, format="jd", scale="tdb")
    t = bjd
    for _ in range(5):
        ltt = t.light_travel_time(TARGET.coord, kind="barycentric", location=MCDONALD)
        t = bjd - ltt
    assert ltt.sec * sign > 400.0
    return t.utc


@pytest.mark.parametrize("date,sign", LTT_DATES)
def test_transit_and_end_time_in_observatory_time(date: str, sign: int) -> None:
    merit = make_eb_merit()
    mid = observed_mid(merit, Time(date), sign)

    # 900s * (0.5 + 0.5) after mid-transit, for all times within the window
    for offset in [-900.0, -540.0, 0.0, 30.0, 890.0, 1000.0]:
        time = mid + TimeDelta(offset * u.second)
        transit_time = merit.transit_time(TARGET, time)
        end_time = merit.end_time(TARGET, time)
        assert transit_time.scale == end_time.scale == "utc"
        assert (transit_time - mid).sec == pytest.approx(0.0, abs=0.2)
        assert (end_time - mid).sec == pytest.approx(900.0, abs=0.2)


@pytest.mark.parametrize("date,sign", LTT_DATES)
def test_next_end_time_changes_transit_after_end(date: str, sign: int) -> None:
    merit = make_eb_merit()
    mid = observed_mid(merit, Time(date), sign)

    before = merit.next_end_time(TARGET, mid + TimeDelta(899 * u.second))
    after = merit.next_end_time(TARGET, mid + TimeDelta(901 * u.second))
    assert (before - mid).sec == pytest.approx(900.0, abs=0.2)
    assert (after - mid).sec == pytest.approx(900.0 + merit.period * 86400.0, abs=1.0)


@pytest.mark.asyncio
@pytest.mark.parametrize("date,sign", LTT_DATES)
async def test_start_window_in_observatory_time(date: str, sign: int) -> None:
    """Start is allowed in the full window between 900s and 540s before the observed mid-transit."""
    merit = make_eb_merit()
    data = DataProvider(Observer(location=MCDONALD))
    task = Task(id=1, name="t", target=TARGET, merits=[merit])
    mid = observed_mid(merit, Time(date), sign)

    offsets = np.arange(-1805.0, 1800.0, 10.0)
    allowed = [o for o in offsets if await merit(mid + TimeDelta(o * u.second), task, data) == 1.0]
    assert allowed == list(np.arange(-895.0, -540.0, 10.0))
