from __future__ import annotations

from typing import TYPE_CHECKING, Any, ClassVar, Literal, Self

import astroplan
import astropy.units as u
import numpy as np
from pydantic import Field, model_validator

from pyobs.utils.time import Time

from .constraint import Constraint

if TYPE_CHECKING:
    from pyobs.robotic import Task

    from ..dataprovider import DataProvider


SunEvent = Literal["sunset", "sunrise"]


def _in_window(time: Time, event: Time | None, start: float, end: float) -> bool:
    """Whether time is within [start, end) hours of the event. False, if there is no event (polar day/night)."""
    if event is None:
        return False
    return bool(start <= (time - event).to_value(u.hour) < end)


class _AstroplanSunEventConstraint(astroplan.Constraint):  # type: ignore[misc]
    """Astroplan counterpart of SunEventConstraint."""

    def __init__(self, event: SunEvent, start: float, end: float) -> None:
        self.event = event
        self.start = start
        self.end = end

    def compute_constraint(self, times: Time, observer: Any, targets: Any) -> np.ndarray:
        from ..dataprovider import nearest_event

        event_func = observer.sun_set_time if self.event == "sunset" else observer.sun_rise_time
        return np.array(
            [_in_window(t, nearest_event(event_func, t), self.start, self.end) for t in np.atleast_1d(times)],
            dtype=bool,
        )


class SunEventConstraint(Constraint):
    """Constraint that is only satisfied within a time window [start, end) relative to the nearest sunset or sunrise.

    Start and end are given in hours, negative values are before the event. Only the start time of a task is checked,
    not its end. Use this, e.g., for calibrations that should start at a given time before sunset or not at all."""

    event: SunEvent = "sunset"
    # not marked as stricter(), since windows for different events can't be compared
    start: float = Field(ge=-12.0, le=12.0, default=0.0)
    end: float = Field(ge=-12.0, le=12.0, default=0.0)
    req_token: ClassVar[str | None] = "SUNEVENT"

    @model_validator(mode="after")
    def check_window(self) -> Self:
        # start == end means an empty window
        if self.start > self.end:
            raise ValueError("Start of window must not be after its end.")
        return self

    def req_fields(self) -> dict[str, tuple[int | float | str, str]]:
        return {"EVENT": (self.event, ""), "START": (float(self.start), "h"), "END": (float(self.end), "h")}

    def to_astroplan(self) -> astroplan.Constraint:
        return _AstroplanSunEventConstraint(self.event, self.start, self.end)

    async def __call__(self, time: Time, task: Task, data: DataProvider) -> bool:
        event = data.nearest_sunset(time) if self.event == "sunset" else data.nearest_sunrise(time)
        return _in_window(time, event, self.start, self.end)


__all__ = ["SunEventConstraint"]
