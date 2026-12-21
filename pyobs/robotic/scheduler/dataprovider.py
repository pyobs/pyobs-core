from __future__ import annotations

import datetime
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache

import astropy.coordinates
import astropy.units as u
from astroplan import Observer
from astropy.coordinates import SkyCoord
from astropy.time import TimeDelta

from pyobs.robotic.scheduler.observationarchiveevolution import (
    ObservationArchiveEvolution,
)
from pyobs.utils.time import Time

from .observingperiod import ObservingMode


def nearest_event(event_func: Callable[..., Time], time: Time) -> Time | None:
    """Returns the event within 12 hours of the given time, or None if there is none (polar day/night).

    Not using astroplan's which="nearest", since that finds nothing close to the event itself, where the previous or
    next event can be just outside the 24 hours it searches.

    Args:
        event_func: Method of an astroplan observer, e.g. `observer.sun_set_time`.
        time: Time to find nearest event for.
    """
    event = event_func(time - TimeDelta(12 * u.hour), which="next")
    return None if event.mask.any() else Time(event.unmasked)


@dataclass
class TaskSuccess:
    date: Time
    night: Time


class DataProvider:
    """Data provider for Merit classes.

    The methods below decorated with ``@cache`` are only safe to call from a single thread at a time -- they're
    used exclusively from within the scheduler's dedicated single-worker executor
    (`pyobs.robotic.scheduler._executor.run_cpu_bound`), never concurrently from the caller's main
    event loop. A new `DataProvider` is created per `schedule()` call, so cache lifetime is bounded
    to one schedule computation and never leaks stale values across runs.
    """

    def __init__(
        self,
        observer: Observer,
        archive: ObservationArchiveEvolution | None = None,
        *,
        mode: ObservingMode | None = None,
    ):
        self.observer = observer
        if archive is not None and mode is not None and archive.periods.mode != mode:
            raise ValueError("DataProvider and archive observing modes must match.")
        self.archive = (
            archive if archive else ObservationArchiveEvolution(observer, mode="night" if mode is None else mode)
        )

    @cache
    def last_sunset(self, time: Time) -> Time:
        """Returns the time of the last sunset."""

        # get last sunset
        return Time(self.observer.sun_set_time(time, which="previous"))

    @cache
    def last_sunrise(self, time: Time) -> Time:
        """Returns the time of the last sunrise."""

        # get last sunset
        return Time(self.observer.sun_rise_time(time, which="previous"))

    @cache
    def nearest_sunset(self, time: Time) -> Time | None:
        """Returns the time of the nearest sunset, before or after the given time, or None if there is none."""
        return nearest_event(self.observer.sun_set_time, time)

    @cache
    def nearest_sunrise(self, time: Time) -> Time | None:
        """Returns the time of the nearest sunrise, before or after the given time, or None if there is none."""
        return nearest_event(self.observer.sun_rise_time, time)

    @cache
    def night(self, time: Time) -> datetime.date:
        """Compatibility name for the selected observing-period key (UTC reset-event date)."""
        return self.archive.periods.key(time)

    @cache
    def period_bounds(self, time: Time) -> tuple[Time, Time]:
        """History bounds shared by prerequisites and per-period observation limits."""
        return self.archive.periods.bounds(self.night(time), time)

    @cache
    def sun(self, time: Time) -> SkyCoord:
        """Returns the Sun's coordinates at the given time."""
        return astropy.coordinates.get_sun(time)

    @cache
    def sun_altaz(self, time: Time) -> SkyCoord:
        """Returns the Sun's AltAz coordinates at the given time, as seen by the observer."""
        return self.observer.sun_altaz(time)

    @cache
    def moon(self, time: Time) -> SkyCoord:
        """Returns the Moon's coordinates at the given time."""
        return astropy.coordinates.get_body("moon", time)

    @cache
    def moon_altaz(self, time: Time) -> SkyCoord:
        """Returns the Moon's AltAz coordinates at the given time, as seen by the observer."""
        return self.observer.moon_altaz(time)

    @cache
    def moon_illumination(self, time: Time) -> float:
        """Returns the Moon's illumination fraction at the given time."""
        return float(self.observer.moon_illumination(time))


__all__ = ["DataProvider"]
