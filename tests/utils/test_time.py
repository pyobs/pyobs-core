from __future__ import annotations

import warnings
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import astropy.units as u
import pytest
from astroplan import Observer, TargetAlwaysUpWarning, TargetNeverUpWarning
from astropy.coordinates import EarthLocation
from astropy.utils import iers

from pyobs.utils.time import Time, parse_time, time_from_filename

# a mid-latitude site, where the sun rises and sets every day
MID_LATITUDE_LOCATION = EarthLocation.from_geodetic(lon=10 * u.deg, lat=50 * u.deg, height=500 * u.m)

# a site above the Arctic circle, which experiences polar day/night
POLAR_LOCATION = EarthLocation.from_geodetic(lon=10 * u.deg, lat=70 * u.deg, height=500 * u.m)


def test_night_obs_uses_sunset_date() -> None:
    observer = Observer(location=MID_LATITUDE_LOCATION, timezone="UTC")
    t = Time("2026-07-16T15:45:50")
    assert t.night_obs(observer) == t.to_datetime().date()


def test_night_obs_stays_on_previous_night_past_equinox_sunrise() -> None:
    # near the equinox, sunset + 12h lands close to sunrise -- a query shortly after sunrise
    # (e.g. a morning calibration script) must still resolve to the night that just ended, not
    # flip to the following night.
    observer = Observer(location=MID_LATITUDE_LOCATION, timezone="UTC")
    before_flip = Time("2026-09-23T05:00:00")
    after_flip = Time("2026-09-23T07:00:00")

    night_before = before_flip.night_obs(observer)
    night_after = after_flip.night_obs(observer)

    assert night_before == night_after == before_flip.to_datetime().date() - timedelta(days=1)


def test_night_obs_falls_back_to_local_date_during_polar_day() -> None:
    observer = Observer(location=POLAR_LOCATION, timezone="UTC")
    t = Time("2026-07-16T15:45:50")

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        night = t.night_obs(observer)

    assert night == t.to_datetime(timezone=observer.timezone).date()


@pytest.fixture(autouse=True)
def offline_iers():
    # auto_max_age=None: the offline table ages with the wall clock and would otherwise make these
    # tests start failing 30 days after the bundled IERS data was released
    with iers.conf.set_temp("auto_download", False), iers.conf.set_temp("auto_max_age", None):
        yield


@pytest.mark.parametrize(
    "longitude, latitude, timezone, start, expected",
    [
        (-76, 41.2, "UTC", "2026-10-14T12:00:00", date(2026, 10, 14)),
        (-76, 41.2, "America/New_York", "2026-10-14T12:00:00", date(2026, 10, 14)),
        (-118.24, 34.05, "America/Los_Angeles", "2026-06-20T12:00:00", date(2026, 6, 20)),
        (151.21, -33.87, "Australia/Sydney", "2026-10-14T12:00:00", date(2026, 10, 14)),
    ],
)
def test_night_obs_stable_from_local_noon_until_next_noon(longitude, latitude, timezone, start, expected):
    observer = Observer(location=EarthLocation.from_geodetic(longitude, latitude), timezone=timezone)
    noon = observer.timezone.localize(datetime.fromisoformat(start))
    # Sample sunset, both midnights and dawn without relying on exact solar-event times.
    for minutes in range(0, 24 * 60, 30):
        assert Time(noon + timedelta(minutes=minutes)).night_obs(observer) == expected
    next_noon = noon + timedelta(days=1)
    assert Time(next_noon - timedelta(microseconds=1)).night_obs(observer) == expected
    for offset in (0, 1):
        assert Time(next_noon + timedelta(microseconds=offset)).night_obs(observer) == expected + timedelta(days=1)


@pytest.mark.parametrize("timezone", ["America/New_York", ZoneInfo("America/New_York")])
@pytest.mark.parametrize(
    "query, anchor, expected",
    [
        ("2026-03-08T07:30:00", "2026-03-07T17:00:00", date(2026, 3, 7)),
        ("2026-11-01T07:30:00", "2026-10-31T16:00:00", date(2026, 10, 31)),
    ],
)
def test_night_obs_localizes_noon_with_its_own_dst_offset(mocker, timezone, query, anchor, expected):
    observer = Observer(location=EarthLocation.from_geodetic(-76, 41.2), timezone=timezone)
    search = mocker.spy(observer, "sun_set_time")
    assert Time(query).night_obs(observer) == expected
    searched_time = search.call_args.args[0]
    assert abs((searched_time - Time(anchor)).to_value(u.second)) < 1e-6
    assert search.call_args.kwargs == {"which": "next"}


@pytest.mark.parametrize("month, warning", [(6, TargetAlwaysUpWarning), (12, TargetNeverUpWarning)])
@pytest.mark.parametrize("hour", [0, 6, 18, 23])
def test_night_obs_polar_fallback_uses_query_local_date(month, warning, hour):
    observer = Observer(location=EarthLocation.from_geodetic(15.6, 78.2), timezone="Europe/Oslo")
    local = observer.timezone.localize(datetime(2026, month, 20, hour))
    with pytest.warns(warning):
        assert Time(local).night_obs(observer) == date(2026, month, 20)


# ---------------------------------------------------------------------- parse_time, time_from_filename


@pytest.mark.parametrize(
    "value, expected",
    [
        ("2024-03-09T03:05:09.660376", (2024, 3, 9, 3, 5, 9, 660376)),
        ("2024-03-09T03:05:09", (2024, 3, 9, 3, 5, 9, 0)),
        ("2024-03-09T03:05:09.123", (2024, 3, 9, 3, 5, 9, 123000)),
        # N.I.N.A. writes 7 fractional digits, cut to microseconds
        ("2024-03-09T03:05:09.1234567", (2024, 3, 9, 3, 5, 9, 123456)),
        (" 2024-03-09T03:05:09 ", (2024, 3, 9, 3, 5, 9, 0)),
        ("2024-03-09 03:05", (2024, 3, 9, 3, 5, 0, 0)),
        ("2024-03-09T03:05:09Z", (2024, 3, 9, 3, 5, 9, 0)),
        ("2024-03-09T05:05:09+02:00", (2024, 3, 9, 3, 5, 9, 0)),
        ("2024-03-09T01:05:09-0200", (2024, 3, 9, 3, 5, 9, 0)),
    ],
)
def test_parse_time(value: str, expected: tuple[int, ...]) -> None:
    assert parse_time(value) == datetime(*expected, tzinfo=UTC)


def test_parse_time_without_zone_is_utc() -> None:
    assert parse_time("2024-03-09T03:05:09").tzinfo == UTC


def test_parse_time_local_timezone() -> None:
    assert parse_time("2024-03-09T05:05:09", "Africa/Johannesburg") == datetime(2024, 3, 9, 3, 5, 9, tzinfo=UTC)
    assert parse_time("2024-03-09T05:05:09", ZoneInfo("Africa/Johannesburg")) == datetime(
        2024, 3, 9, 3, 5, 9, tzinfo=UTC
    )


def test_parse_time_zone_in_value_wins_over_timezone() -> None:
    assert parse_time("2024-03-09T03:05:09Z", "Africa/Johannesburg") == datetime(2024, 3, 9, 3, 5, 9, tzinfo=UTC)


def test_parse_time_date_and_time_of_day() -> None:
    assert parse_time("2024-03-09", time_of_day="03:05:09.5") == datetime(2024, 3, 9, 3, 5, 9, 500000, tzinfo=UTC)


@pytest.mark.parametrize(
    "value, time_of_day", [("yesterday", None), ("2024-03-09", None), ("2024-03-09", "noon"), ("2024-13-09", None)]
)
def test_parse_time_garbage(value: str, time_of_day: str | None) -> None:
    with pytest.raises(ValueError):
        parse_time(value, time_of_day=time_of_day)


def test_time_from_filename() -> None:
    assert time_from_filename("raw_ccd1_20261113_213005.jpg", "raw_ccd1_%Y%m%d_%H%M%S.jpg") == datetime(
        2026, 11, 13, 21, 30, 5, tzinfo=UTC
    )


def test_time_from_filename_uses_last_path_component() -> None:
    assert time_from_filename(
        "/cache/export/20261113/raw_ccd1_20261113_213005.jpg", "raw_ccd1_%Y%m%d_%H%M%S.jpg"
    ) == datetime(2026, 11, 13, 21, 30, 5, tzinfo=UTC)


@pytest.mark.parametrize(
    "name, expected",
    [
        # Europe/Berlin: CET (+1) in winter, CEST (+2) in summer
        ("img_20260115-120000.jpg", datetime(2026, 1, 15, 11, 0, tzinfo=UTC)),
        ("img_20260715-120000.jpg", datetime(2026, 7, 15, 10, 0, tzinfo=UTC)),
        # the night of the switch to summer time, before and after 02:00 local
        ("img_20260329-013000.jpg", datetime(2026, 3, 29, 0, 30, tzinfo=UTC)),
        ("img_20260329-033000.jpg", datetime(2026, 3, 29, 1, 30, tzinfo=UTC)),
    ],
)
def test_time_from_filename_local_zone_across_dst(name: str, expected: datetime) -> None:
    assert time_from_filename(name, "img_%Y%m%d-%H%M%S.jpg", "Europe/Berlin") == expected


def test_time_from_filename_zone_in_format() -> None:
    assert time_from_filename("img_20260115-120000+0100.jpg", "img_%Y%m%d-%H%M%S%z.jpg", "Asia/Tokyo") == datetime(
        2026, 1, 15, 11, 0, tzinfo=UTC
    )


def test_time_from_filename_mismatch() -> None:
    with pytest.raises(ValueError, match="doesn't match"):
        time_from_filename("allsky.jpg", "raw_ccd1_%Y%m%d_%H%M%S.jpg")
