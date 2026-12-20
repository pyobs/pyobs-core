from __future__ import annotations

from typing import TYPE_CHECKING, Literal, Self

import astropy.units as u
from astropy.time import TimeDelta
from pydantic import Field, PrivateAttr, model_validator

from pyobs.utils.time import Time

from .merit import Merit

if TYPE_CHECKING:
    from pyobs.robotic import Task

    from ..dataprovider import DataProvider


TimeUnit = Literal["s", "min", "h", "hr", "d", "yr"]


class IntervalMerit(Merit):
    """Merit function that pauses a task for some time after a given number of observations.

    After ``count`` completed observations, the task is blocked for ``interval``, starting with the last of them. The
    observations only count together if they all started within ``window``. Every observation counts for one pause only,
    so after a pause, another ``count`` observations are possible.

    With the default ``count`` of 1, this enforces an interval between observations.
    """

    # length of pause, in given unit
    interval: float = Field(ge=0.0, le=31536000.0, default=0.0)
    unit: Literal["s", "min", "h", "hr", "d", "wk", "yr"] = "s"
    # number of completed observations before the pause
    count: int = Field(ge=1, le=999, default=1)
    # time within which these observations must have started, in given unit, defaults to interval
    window: float | None = Field(ge=0.0, le=31536000.0, default=None)

    _interval: TimeDelta = PrivateAttr()
    _window: float = PrivateAttr(default=0.0)  # seconds

    model_config = {"arbitrary_types_allowed": True}

    @model_validator(mode="after")
    def calculate_derived(self) -> Self:
        unit = u.Unit(self.unit)
        self._interval = TimeDelta(self.interval * unit)
        self._window = float((self.interval if self.window is None else self.window) * unit.to(u.s))
        return self

    def max_value(self) -> float:
        return 1.0

    async def __call__(self, time: Time, task: Task, data: DataProvider) -> float:
        from ...observation import ObservationState

        # get all completed observations for task
        observations = await data.archive.observations_for_task(task=task)
        observations = observations.filter(state=ObservationState.COMPLETED)

        # if last pause started within the given interval, return 0.0
        pause = self._last_pause([obs.start for obs in observations])
        return 0.0 if pause is not None and pause >= time - self._interval else 1.0

    def _last_pause(self, starts: list[Time]) -> Time | None:
        """Returns the start time of the observation that triggered the last pause, or None if there was none."""
        pause: Time | None = None
        group: list[float] = []
        for start in sorted(starts, key=lambda t: t.unix):
            # collect observations, dropping those that are too old to count together with this one
            group = [t for t in group if t >= start.unix - self._window]
            group.append(start.unix)

            # enough for a pause? then start counting again
            if len(group) >= self.count:
                pause = start
                group = []
        return pause


__all__ = ["IntervalMerit"]
