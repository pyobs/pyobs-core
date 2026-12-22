"""Tests for WeatherAwareMixin's use of Proxy.wait_for_state's max_age -- see
specs/plans/state-freshness-max-age.md."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from pyobs.interfaces import IWeather, WeatherState
from pyobs.modules.roof import DummyRoof
from pyobs.utils.enums import MotionStatus
from pyobs.utils.exceptions import ParkError


class _FakeProxyContext:
    """Minimal async context manager standing in for Object.proxy()'s _ProxyContext."""

    def __init__(self, proxy: object) -> None:
        self._proxy = proxy

    async def __aenter__(self) -> object:
        return self._proxy

    async def __aexit__(self, *exc: object) -> bool:
        return False


async def _run_one_weather_check_iteration(roof: DummyRoof, fake_proxy: object) -> None:
    """Runs WeatherAwareMixin's private background-check loop just long enough for one
    iteration (it blocks on asyncio.sleep(10) between iterations), then cancels it."""
    roof.proxy = MagicMock(return_value=_FakeProxyContext(fake_proxy))  # type: ignore[method-assign]

    check = getattr(roof, "_WeatherAwareMixin__weather_check")
    task = asyncio.create_task(check())
    await asyncio.sleep(0.05)
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


@pytest.mark.asyncio
async def test_weather_check_passes_default_max_age_to_wait_for_state() -> None:
    roof = DummyRoof(weather="weatherstation")
    fake_proxy = AsyncMock()
    fake_proxy.wait_for_state = AsyncMock(return_value=WeatherState(good=True))

    await _run_one_weather_check_iteration(roof, fake_proxy)

    fake_proxy.wait_for_state.assert_called_once_with(IWeather, timeout=5.0, max_age=120.0)


@pytest.mark.asyncio
async def test_weather_check_passes_configured_max_age_to_wait_for_state() -> None:
    roof = DummyRoof(weather="weatherstation", weather_max_age=30.0)
    fake_proxy = AsyncMock()
    fake_proxy.wait_for_state = AsyncMock(return_value=WeatherState(good=True))

    await _run_one_weather_check_iteration(roof, fake_proxy)

    fake_proxy.wait_for_state.assert_called_once_with(IWeather, timeout=5.0, max_age=30.0)


async def _run_weather_checks(roof: DummyRoof, states: list[WeatherState | None]) -> None:
    """Runs the check loop for len(states) iterations, wait_for_state() returning one entry each, with the 10 s
    sleep between iterations skipped."""
    real_sleep = asyncio.sleep
    results = iter(states)

    async def wait_for_state(*args: object, **kwargs: object) -> WeatherState | None:
        try:
            return next(results)
        except StopIteration:
            raise asyncio.CancelledError()

    fake_proxy = AsyncMock()
    fake_proxy.wait_for_state = wait_for_state
    roof.proxy = MagicMock(return_value=_FakeProxyContext(fake_proxy))  # type: ignore[method-assign]

    async def fast_sleep(delay: float) -> None:
        await real_sleep(0)

    check = getattr(roof, "_WeatherAwareMixin__weather_check")
    with patch("pyobs.mixins.weatheraware.asyncio.sleep", fast_sleep):
        with contextlib.suppress(asyncio.CancelledError):
            await check()
    await real_sleep(0.01)  # let the fire-and-forget park tasks run


@pytest.mark.asyncio
async def test_weather_check_gives_grace_to_missing_or_stale_state() -> None:
    """None from wait_for_state() ("never published" or "published but stale past max_age") must not park on
    the first or second miss, e.g. right after a module start with an empty state cache (pyobs-core#1005)."""
    roof = DummyRoof(weather="weatherstation", weather_max_age=30.0)
    roof.park = AsyncMock()  # type: ignore[method-assign]

    await _run_weather_checks(roof, [None, None])

    assert roof.is_weather_good() is False  # no good state known yet
    roof.park.assert_not_called()


@pytest.mark.asyncio
async def test_weather_check_parks_after_three_missing_states_and_logs_reason(
    caplog: pytest.LogCaptureFixture,
) -> None:
    roof = DummyRoof(weather="weatherstation", weather_max_age=30.0)
    roof.park = AsyncMock()  # type: ignore[method-assign]

    with caplog.at_level(logging.INFO, logger="pyobs.mixins.weatheraware"):
        await _run_weather_checks(roof, [None, None, None])

    roof.park.assert_called_once()
    assert any("weather state unavailable or older than 30 s, 3 checks in a row" in r.message for r in caplog.records)


@pytest.mark.asyncio
async def test_weather_check_good_state_resets_the_failure_count() -> None:
    roof = DummyRoof(weather="weatherstation")
    roof.park = AsyncMock()  # type: ignore[method-assign]

    await _run_weather_checks(roof, [None, None, WeatherState(good=True), None, None])

    assert roof.is_weather_good() is True
    roof.park.assert_not_called()


@pytest.mark.asyncio
async def test_weather_check_parks_at_once_on_bad_state_and_logs_reason(caplog: pytest.LogCaptureFixture) -> None:
    roof = DummyRoof(weather="weatherstation")
    roof.park = AsyncMock()  # type: ignore[method-assign]

    with caplog.at_level(logging.INFO, logger="pyobs.mixins.weatheraware"):
        await _run_weather_checks(roof, [WeatherState(good=False)])

    roof.park.assert_called_once()
    assert any("Shutting down: weather is bad." in r.message for r in caplog.records)


@pytest.mark.asyncio
async def test_weather_check_treats_fresh_good_state_as_good_weather() -> None:
    roof = DummyRoof(weather="weatherstation", weather_max_age=30.0)
    fake_proxy = AsyncMock()
    fake_proxy.wait_for_state = AsyncMock(return_value=WeatherState(good=True))

    await _run_one_weather_check_iteration(roof, fake_proxy)

    assert roof.is_weather_good() is True


@pytest.mark.asyncio
async def test_set_bad_weather_does_not_retry_park_while_in_error_state() -> None:
    """Regression test: a device stuck in MotionStatus.ERROR must not have park() called on
    every bad-weather check -- that's exactly what BrotRoof/BrotTelescope's park() raises
    ParkError for, and repeated fire-and-forget calls flooded the logs with
    'Task exception was never retrieved'."""
    roof = DummyRoof(weather="weatherstation")
    await roof._change_motion_status(MotionStatus.ERROR)
    roof.park = AsyncMock(side_effect=ParkError("Roof is in error state. Cannot close."))  # type: ignore[method-assign]

    set_bad_weather = getattr(roof, "_WeatherAwareMixin__set_bad_weather")
    await set_bad_weather()
    await set_bad_weather()
    await set_bad_weather()

    roof.park.assert_not_called()


@pytest.mark.asyncio
async def test_failing_park_is_retried_but_logged_once(caplog: pytest.LogCaptureFixture) -> None:
    roof = DummyRoof(weather="weatherstation")
    roof.park = AsyncMock(side_effect=ParkError("Cabinet key is on Local."))  # type: ignore[method-assign]
    set_bad_weather = getattr(roof, "_WeatherAwareMixin__set_bad_weather")

    with caplog.at_level(logging.INFO, logger="pyobs.mixins.weatheraware"):
        for _ in range(3):
            await set_bad_weather()

    assert roof.park.call_count == 3
    messages = [r.getMessage() for r in caplog.records]
    assert sum("Shutting down" in m for m in messages) == 1
    assert sum("Could not park" in m for m in messages) == 1


@pytest.mark.asyncio
async def test_failing_park_is_logged_again_on_new_error_and_after_reminder_time(
    caplog: pytest.LogCaptureFixture,
) -> None:
    roof = DummyRoof(weather="weatherstation")
    roof.park = AsyncMock(  # type: ignore[method-assign]
        side_effect=[ParkError("one"), ParkError("two"), ParkError("two"), None]
    )
    set_bad_weather = getattr(roof, "_WeatherAwareMixin__set_bad_weather")

    with caplog.at_level(logging.INFO, logger="pyobs.mixins.weatheraware"):
        await set_bad_weather()
        await set_bad_weather()
        with patch("pyobs.mixins.weatheraware.PARK_FAILURE_REMINDER", 0.0):
            await set_bad_weather()
        await set_bad_weather()

    messages = [r.getMessage() for r in caplog.records]
    assert sum("Could not park" in m for m in messages) == 3
    assert "Parked after earlier failures." in messages


@pytest.mark.asyncio
async def test_hanging_park_is_given_up_and_retried() -> None:
    """A park() that never returns must not silence all later bad weather."""
    roof = DummyRoof(weather="weatherstation")
    calls = 0

    async def park(**kwargs: object) -> None:
        nonlocal calls
        calls += 1
        # as a driver would leave it when cancelled in the middle of closing
        await roof._change_motion_status(MotionStatus.PARKING)
        await asyncio.Event().wait()

    roof.park = park  # type: ignore[method-assign]
    set_bad = getattr(roof, "_WeatherAwareMixin__set_bad_weather")

    with patch("pyobs.mixins.weatheraware.PARK_TIMEOUT", 0.05):
        await set_bad()
        await set_bad()

    assert calls == 2
