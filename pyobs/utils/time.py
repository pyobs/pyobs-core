"""
TODO: write doc
"""

__title__ = "Time"

import zoneinfo
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from typing import cast

import astropy.time
import astropy.units as u
from astroplan import Observer


class Time(astropy.time.Time):
    """Hashable Time class."""

    _now_offset = astropy.time.TimeDelta(0 * u.second)

    def __hash__(self) -> int:
        if self.ndim != 0:
            raise TypeError(f"unhashable type: '{self.__class__.__name__}'")
        return hash((self.jd1, self.jd2, self.scale))

    @classmethod
    def set_offset_to_now(cls, delta: astropy.time.TimeDelta) -> None:
        """Shifts what :meth:`now` returns by ``delta``, without affecting the system clock.

        For simulation/testing scenarios that need to run at an arbitrary point in time.
        """
        cls._now_offset = delta

    @classmethod
    def now(cls) -> "Time":
        """
        Creates a new object corresponding to the instant in time this
        method is called.

        .. note::
            "Now" is determined using the `~datetime.datetime.utcnow`
            function, so its accuracy and precision is determined by that
            function.  Generally that means it is set by the accuracy of
            your system clock.

        Returns:
            A new `Time` object (or a subclass of `Time` if this is called from
            such a subclass) at the current time.
        """
        # call `utcnow` immediately to be sure it's ASAP
        dtnow = datetime.now(UTC)
        return cast(Time, Time(val=dtnow, format="datetime", scale="utc") + Time._now_offset)

    def night_obs(self, observer: Observer) -> date:
        """Returns the night for this time, i.e. the date of the start of the current night.

        The boundary is local civil noon in the observer's timezone. All times from
        noon until the next noon use the local date of the sunset after that opening
        noon, keeping evening exposures and morning calibrations on the same night.
        If no sunset is found (e.g. polar day/night), use the query's local calendar
        date instead; that fallback can change at midnight.

        Args:
            observer: Observer object to use.

        Returns:
            Night for this time.
        """

        timezone = observer.timezone
        local_time = self.to_datetime(timezone=timezone)
        noon_date = local_time.date()
        if local_time.hour < 12:
            noon_date -= timedelta(days=1)
        noon = datetime.combine(noon_date, time(12))
        # Localize the anchor independently: the query may have crossed a DST change
        # since that noon. pytz requires localize(), while other tzinfo uses replace().
        if hasattr(timezone, "localize"):
            noon = timezone.localize(noon)
        else:
            noon = noon.replace(tzinfo=timezone)
        sunset = observer.sun_set_time(Time(noon), which="next")
        if sunset.masked:
            # sun doesn't cross the horizon within the search window, e.g. polar day/night,
            # so fall back to the observer's local calendar date
            return cast(date, local_time.date())
        return sunset.to_datetime(timezone=timezone).date()


def _zone(timezone: str | tzinfo | None) -> tzinfo:
    """Time zone from a name (e.g. "Europe/Berlin"), a tzinfo, or None for UTC."""
    if timezone is None:
        return UTC
    if isinstance(timezone, tzinfo):
        return timezone
    return UTC if timezone.upper() == "UTC" else zoneinfo.ZoneInfo(timezone)


def parse_time(value: str, timezone: str | tzinfo | None = None, time_of_day: str | None = None) -> datetime:
    """Parse an ISO 8601 timestamp, as written by third-party capture software, into an aware UTC datetime.

    Uses :meth:`datetime.datetime.fromisoformat`, so it accepts a ``T`` or space separator, missing seconds, more
    than six fractional digits (cut to microseconds), and a ``Z`` or ``+hh:mm`` suffix, which
    :class:`astropy.time.Time` doesn't. In addition, it takes zone-less timestamps to be in ``timezone``, and a date
    only together with ``time_of_day`` (the old FITS ``DATE-OBS`` plus ``TIME-OBS`` convention) instead of silently
    using midnight.

    Args:
        value: Timestamp, e.g. "2024-03-09T03:05:09.1234567" or "2024-03-09 05:05+02:00".
        timezone: Zone of timestamps that don't carry one, as a name (e.g. "Europe/Berlin") or tzinfo. Default UTC.
        time_of_day: Time of day, e.g. "03:05:09.5", if ``value`` holds a date only.

    Returns:
        Timestamp as aware datetime in UTC.

    Raises:
        ValueError: If the timestamp can't be parsed, or holds a date only and no ``time_of_day`` is given.
    """
    value = value.strip()
    try:
        day = date.fromisoformat(value)
    except ValueError:
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            raise ValueError(f"Can't parse timestamp {value!r}.") from None
    else:
        if time_of_day is None:
            raise ValueError(f"Timestamp {value!r} has no time of day.")
        try:
            parsed = datetime.combine(day, time.fromisoformat(time_of_day.strip()))
        except ValueError:
            raise ValueError(f"Can't parse time of day {time_of_day!r}.") from None

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=_zone(timezone))
    return parsed.astimezone(UTC)


def time_from_filename(filename: str, fmt: str, timezone: str | tzinfo | None = None) -> datetime:
    """Parse a timestamp from a file name.

    Args:
        filename: File name (a path is reduced to its last component).
        fmt: :func:`~datetime.datetime.strptime` format of the whole file name, e.g. "allsky_%Y%m%d-%H%M%S.jpg".
        timezone: Zone of the timestamp in the name, unless the format contains one (``%z``). Default UTC.

    Returns:
        Timestamp as aware datetime in UTC.

    Raises:
        ValueError: If the file name doesn't match the format.
    """
    name = filename.rsplit("/", 1)[-1]
    try:
        parsed = datetime.strptime(name, fmt)
    except ValueError:
        raise ValueError(f"File name {name!r} doesn't match {fmt!r}.") from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=_zone(timezone))
    return parsed.astimezone(UTC)


__all__ = ["Time", "parse_time", "time_from_filename"]
