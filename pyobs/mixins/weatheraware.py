from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from pyobs.events import BadWeatherEvent, Event, GoodWeatherEvent
from pyobs.interfaces import IMotion, IWeather
from pyobs.mixins import MotionStatusMixin
from pyobs.modules import Module
from pyobs.utils.enums import MotionStatus
from pyobs.utils.exceptions import ParkError, PyobsError

log = logging.getLogger(__name__)

# how often a park() that keeps failing with the same error is logged again, in seconds
PARK_FAILURE_REMINDER = 600.0
# seconds after which a park() in bad weather is given up and tried again
PARK_TIMEOUT = 600.0


class WeatherAwareMixin:
    """Mixin for IMotion devices that should park(), when weather gets bad."""

    __module__ = "pyobs.mixins"

    def __init__(self, weather: str | IWeather | None = None, weather_max_age: float = 120.0, **kwargs: Any):
        self.__weather = weather
        self.__weather_max_age = weather_max_age
        self.__is_weather_good: bool | None = None
        self.__last_park_attempt: float | None = None
        self.__weatheraware_is_error_state = False
        self.__weatheraware_lock = asyncio.Lock()
        self.__weather_check_failures = 0
        self.__bad_weather_reason = "weather is bad"
        self.__park_failure: str | None = None
        self.__park_failure_logged = 0.0
        self.__park_timed_out = False
        this = self
        if isinstance(self, Module):
            if weather is not None:
                self.add_background_task(this.__weather_check, True)
        else:
            raise ValueError("This is not a module.")

        super().__init__(**kwargs)

    async def open(self) -> None:
        """Open mixin."""
        # subscribe to events
        this = self
        if self.__weather is not None and isinstance(self, Module) and self._comm is not None:
            await self.comm.register_event(BadWeatherEvent, this.__on_bad_weather)
            await self.comm.register_event(GoodWeatherEvent, this._on_good_weather)

    async def __on_bad_weather(self, event: Event, sender: str) -> bool:
        """Abort exposure if a bad weather event occurs.

        Args:
            event: The bad weather event.
            sender: Who sent it.
        """

        # check
        if not isinstance(event, BadWeatherEvent):
            raise ValueError("Wrong event type.")

        # park
        asyncio.create_task(self.__set_bad_weather("received a bad weather event"))
        return True

    async def __set_bad_weather(self, reason: str = "weather is bad") -> None:
        """Park the device, if it isn't parked already.

        Args:
            reason: Why, for the log.
        """
        # locked?
        if self.__weatheraware_lock.locked():
            return

        # get lock
        async with self.__weatheraware_lock:
            # get motion status and error state
            msi = self
            if isinstance(msi, MotionStatusMixin) and isinstance(msi, IMotion):
                motion_status = msi.motion_status() if hasattr(msi, "motion_status") else MotionStatus.UNKNOWN
                is_error_state = motion_status == MotionStatus.ERROR
            else:
                log.error("This is not a MotionStatusMixin/IMotion.")
                return

            # do we need to park? After a park() that timed out, PARKING may be all that is left of it
            parking = motion_status == MotionStatus.PARKING and not self.__park_timed_out
            if motion_status != MotionStatus.PARKED and not parking:
                # error state?
                if is_error_state:
                    # only log once when entering error state, and never try to park
                    # while it persists -- park() would just raise again every cycle
                    if not self.__weatheraware_is_error_state:
                        log.error("Telescope is in error mode, cannot park.")
                else:
                    # park() is retried every few seconds, so don't announce each attempt after a failed one
                    if self.__park_failure is None:
                        log.info("Shutting down: %s.", reason)
                    try:
                        # a park() that never returns would hold the lock and silence all later bad weather
                        await asyncio.wait_for(msi.park(), PARK_TIMEOUT)
                    except TimeoutError:
                        self.__park_timed_out = True
                        self.__log_park_failure(ParkError(f"park() did not finish within {PARK_TIMEOUT:.0f} s."))
                    except Exception as e:
                        self.__log_park_failure(e)
                    else:
                        self.__park_timed_out = False
                        if self.__park_failure is not None:
                            log.info("Parked after earlier failures.")
                            self.__park_failure = None
            elif motion_status == MotionStatus.PARKED:
                # parked by other means
                self.__park_failure = None
                self.__park_timed_out = False

            # save error state
            self.__weatheraware_is_error_state = is_error_state

    def __log_park_failure(self, error: Exception) -> None:
        """Log a failed park(), but only if the error is new or was last logged PARK_FAILURE_REMINDER ago.

        Args:
            error: What park() raised.
        """
        message = f"{type(error).__name__}: {error}"
        now = time.monotonic()
        if message == self.__park_failure and now - self.__park_failure_logged < PARK_FAILURE_REMINDER:
            return

        # a traceback only helps for errors that aren't ours
        log.error(
            "Could not park in bad weather, will keep trying: %s", error, exc_info=not isinstance(error, PyobsError)
        )
        self.__park_failure = message
        self.__park_failure_logged = now

    async def _on_good_weather(self, event: Event, sender: str) -> bool:
        """Change status of weather.

        Args:
            event: The good weather event.
            sender: Who sent it.
        """

        # check
        if not isinstance(event, GoodWeatherEvent):
            raise ValueError("Wrong event type.")

        # weather is good
        self.__is_weather_good = True
        return True

    async def __weather_check(self) -> None:
        """Thread for continuously checking for good weather"""

        # module?
        this = self
        if isinstance(self, Module):
            module = self

            # run until closing
            while True:
                # got a weather module?
                if this.__weather is None:
                    # weather is always good
                    this.__is_weather_good = True

                else:
                    try:
                        # get good status
                        async with module.proxy(this.__weather, IWeather) as proxy:
                            weather_state = await proxy.wait_for_state(
                                IWeather, timeout=5.0, max_age=this.__weather_max_age
                            )
                        if weather_state is None:
                            # nothing arrived within the timeout, or the cached state is older than max_age
                            this.__count_failed_check(
                                f"weather state unavailable or older than {this.__weather_max_age:.0f} s"
                            )
                        else:
                            this.__weather_check_failures = 0
                            this.__is_weather_good = weather_state.good
                            this.__bad_weather_reason = "weather is bad"
                            if weather_state.good:
                                # next bad weather is a new story, log it in full
                                this.__park_failure = None

                    except Exception as e:
                        this.__count_failed_check(f"weather module not reachable ({type(e).__name__}: {e})")

                # if not good, park now
                if this.__is_weather_good is False:
                    asyncio.create_task(this.__set_bad_weather(this.__bad_weather_reason))

                # sleep a little
                await asyncio.sleep(10)

        else:
            # not a module
            raise ValueError("This is not a module.")

    def __count_failed_check(self, reason: str) -> None:
        """A check gave no usable weather state (module not reachable, or state missing or stale).

        This can be a real outage, but right after startup (or after any gap in the state) it is usually
        just that presence/roster or the first publish hasn't arrived yet. So don't jump to bad weather
        (and park) on the first miss, only once it persists across a few checks.

        Args:
            reason: What was missing, logged when it leads to parking.
        """
        self.__weather_check_failures += 1
        if self.__weather_check_failures >= 3:
            self.__is_weather_good = False
            self.__bad_weather_reason = f"{reason}, {self.__weather_check_failures} checks in a row"

    def is_weather_good(self) -> bool:
        if self.__weather is None:
            return True
        else:
            return self.__is_weather_good is True


__all__ = ["WeatherAwareMixin"]
