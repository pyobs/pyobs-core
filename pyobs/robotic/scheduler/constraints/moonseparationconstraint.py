from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar

import astroplan
import astropy.units as u
import numpy as np
from astropy.coordinates import SkyCoord
from pydantic import Field

from .constraint import Constraint, stricter

if TYPE_CHECKING:
    from pyobs.robotic import Task
    from pyobs.utils.time import Time

    from ..dataprovider import DataProvider


class MoonSeparationConstraint(Constraint):
    """Moon separation constraint."""

    check_end: ClassVar[bool] = True
    cost: float = 3.0
    target_dependent: bool = True
    min_distance: float = Field(ge=0.0, le=180.0, default=30.0, json_schema_extra=stricter("higher"))
    req_token: ClassVar[str | None] = "MOONDIST"

    def req_fields(self) -> dict[str, tuple[int | float | str, str]]:
        return {"MIN": (float(self.min_distance), "deg")}

    def to_astroplan(self) -> astroplan.MoonSeparationConstraint:
        return astroplan.MoonSeparationConstraint(min=self.min_distance * u.deg)

    async def __call__(self, time: Time, task: Task, data: DataProvider) -> bool:
        if task.target is None:
            return True
        coord = task.target.coordinates(time)
        moon_separation = data.moon(time).separation(coord, origin_mismatch="ignore")  # type: ignore[unexpected-keyword]
        return float(moon_separation.degree) >= self.min_distance

    async def filter_skycoord(self, time: Time, coords: SkyCoord, data: DataProvider) -> np.ndarray:
        moon = data.moon(time)
        separations = moon.separation(coords, origin_mismatch="ignore").deg  # type: ignore[unexpected-keyword]
        return np.asarray(separations >= self.min_distance, dtype=np.bool_)


__all__ = ["MoonSeparationConstraint"]
