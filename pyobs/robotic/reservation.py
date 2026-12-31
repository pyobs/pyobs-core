from __future__ import annotations

from typing import Any

from astropydantic import AstroPydanticTime

from pyobs.utils.serialization import BaseModel
from pyobs.utils.time import Time


class Reservation(BaseModel):
    """Time in which the telescope is used without the robot, e.g. for a public night."""

    id: Any | None = None
    start: AstroPydanticTime
    end: AstroPydanticTime
    blocked_start: AstroPydanticTime
    """Start of the time to keep free. Before ``start``, if the cameras have to be warmed up."""
    blocked_end: AstroPydanticTime
    cameras_unplugged: bool = True
    """Whether cameras will be unplugged or used with other software."""

    def overlaps(self, start: Time, end: Time) -> bool:
        """Whether the given time overlaps the time to keep free. Touching it is fine."""
        return bool(start < self.blocked_end and end > self.blocked_start)

    def is_blocked(self, time: Time) -> bool:
        """Whether the given time is in the time to keep free."""
        return bool(self.blocked_start <= time < self.blocked_end)


__all__ = ["Reservation"]
