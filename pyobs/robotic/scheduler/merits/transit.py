from __future__ import annotations

from typing import TYPE_CHECKING, Self

import astropy.units as u
from astropy.coordinates import EarthLocation, SkyCoord
from astropy.time import TimeDelta
from pydantic import Field, PrivateAttr, model_validator

from pyobs.utils.time import Time

from .merit import Merit

if TYPE_CHECKING:
    from pyobs.robotic import Task

    from ..dataprovider import DataProvider
    from ..targets import Target

# max. difference between UTC and BJD(TDB): light travel time (up to ~500s) plus TDB-UTC (~69s)
MAX_BJD_OFFSET = 600.0 / 86400.0

# the Earth's radius changes the light travel time by ~20ms only, so the geocentre is good enough
GEOCENTRE = EarthLocation.from_geocentric(0.0, 0.0, 0.0, unit=u.m)


class TransitMerit(Merit):
    """Merit function for observing transits.

    The ephemeris (``jd0``, ``period``) is in BJD(TDB), while all times passed to and returned from the methods are
    times at the observatory.
    """

    # BJD(TDB) of first transit (mid-transit)
    jd0: float = Field(default=2450000, ge=2400000, le=2499999, json_schema_extra={"decimals": 9})
    # period in days
    period: float = Field(default=1.0, ge=0.01, le=9999, json_schema_extra={"decimals": 9})
    # transit duration in seconds
    duration: float = Field(default=1.0, ge=1, le=99999)
    # start observation this ingress*duration before 1st contact
    ingress: float = Field(default=0.2, ge=0, le=5)
    # start observation not later than over*duration before 1st contact
    over: float = Field(default=0.0, ge=0, le=5)
    # minimum scheduling window in minutes; ensures the transit can be picked even for short transits
    min_window: float = Field(default=5.0, ge=0, le=60)

    _duration: float = PrivateAttr(default=0.0)
    _ingress: float = PrivateAttr(default=0.0)
    _over: float = PrivateAttr(default=0.0)
    _min_window: float = PrivateAttr(default=0.0)

    @model_validator(mode="after")
    def calculate_derived(self) -> Self:
        self._duration = self.duration / 86400.0 / self.period
        self._ingress = self.ingress * self.duration / 86400.0 / self.period
        self._over = self.over * self.duration / 86400.0 / self.period
        self._min_window = self.min_window / (24.0 * 60.0 * self.period)
        return self

    def max_value(self) -> float:
        return 1.0

    async def __call__(self, time: Time, task: Task, data: DataProvider) -> float:
        if task.target is None:
            return 0.0

        # fast-path: find nearest mid-transit to the given time and check distance, allowing for the
        # difference between the (uncorrected) time and BJD(TDB)
        n = round((time.jd - self.jd0) / self.period)
        mid_jd = self.jd0 + n * self.period
        window_half = max((self._duration / 2.0 + self._ingress) * self.period, self._min_window)  # days
        if abs(time.jd - mid_jd) > window_half + MAX_BJD_OFFSET:
            return 0.0

        # current phase (expensive barycentric correction only when near transit)
        phi = self.phase_for_jd(task.target.coordinates(time), data.observer.location, time)

        # check
        return float(1.0 - self._duration / 2.0 - self._ingress <= phi <= 1.0 - self._duration / 2.0 - self._over)

    def transit_time(self, target: Target | None, time: Time | None = None) -> Time:
        """Returns the time of the mid-transit nearest to the given time.

        Args:
            target: Target for the light travel time correction. If None, only the time scale is converted.
            time: Time to find transit for, defaults to now.

        Returns:
            Mid-transit as observed at the observatory, in UTC.
        """
        return self._transit_time(self.periods_since_jd0(target, time), target)

    def end_time(self, target: Target | None, time: Time | None = None) -> Time:
        """Returns the time until which observations should run: mid-transit + duration/2 + ingress buffer.

        Uses the transit nearest to the given time, so the returned time can be in the past.

        Args:
            target: Target for the light travel time correction. If None, only the time scale is converted.
            time: Time to find transit for, defaults to now.

        Returns:
            End of observations at the observatory, in UTC.
        """
        return self._end_time(self.periods_since_jd0(target, time), target)

    def next_end_time(self, target: Target | None, time: Time) -> Time:
        """Same as end_time(), but uses the following transit, if the window of the nearest one is already over."""
        n = self.periods_since_jd0(target, time)
        end = self._end_time(n, target)
        return end if end > time else self._end_time(n + 1, target)

    def periods_since_jd0(self, target: Target | None = None, time: Time | None = None) -> int:
        """Returns the number of the transit nearest to the given time (default: now)."""
        if time is None:
            time = Time.now()
        if target is None:
            bjd = float(time.tdb.jd)
        else:
            bjd = self.jd_to_hjd(target.coordinates(time), GEOCENTRE, time)
        return round((bjd - self.jd0) / self.period)

    def _transit_time(self, n: int, target: Target | None) -> Time:
        """Returns the time at the observatory, in UTC, of the n-th mid-transit."""
        bjd = Time(self.jd0 + n * self.period, format="jd", scale="tdb")
        if target is None:
            return bjd.utc

        # the light travel time changes by <0.1s within the <10min between BJD and observatory time, so no need
        # to iterate
        ltt = bjd.light_travel_time(target.coordinates(bjd), kind="barycentric", location=GEOCENTRE)
        return (bjd - ltt).utc

    def _end_time(self, n: int, target: Target | None) -> Time:
        """Returns the end of observations at the observatory, in UTC, for the n-th transit."""
        offset = self.duration / 2.0 + self.ingress * self.duration
        return self._transit_time(n, target) + TimeDelta(offset * u.second)

    def phase_for_jd(self, target: SkyCoord, location: EarthLocation, time: Time) -> float:
        hjd = self.jd_to_hjd(target, location, time)
        phi = ((hjd - self.jd0) % self.period) / self.period
        return phi if phi >= 0 else phi + 1.0

    @staticmethod
    def jd_to_hjd(target: SkyCoord, location: EarthLocation, time: Time) -> float:
        t_bjd = time.light_travel_time(target, kind="barycentric", location=location)
        bjd = (time + t_bjd).tdb.jd
        return float(bjd)


__all__ = ["TransitMerit"]
