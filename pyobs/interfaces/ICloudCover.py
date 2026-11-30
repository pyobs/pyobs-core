from __future__ import annotations

from abc import ABCMeta, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from ..utils.time import Time
from .interface import Interface


@dataclass
class CloudCoverState:
    total: float | None = None  # cloud fraction of the whole sky; 0 = clear, 1 = overcast
    zenith: float | None = None  # cloud fraction near the zenith; None: not enough usable data
    sky_brightness: float | None = None  # V mag/arcsec^2 at the zenith, night only
    extinction: float | None = None  # mag, mean over the whole sky
    limiting_magnitude: float | None = None  # mag, mean over the whole sky
    pipeline: str = ""  # "day" or "night"
    obs_time: Time = field(default_factory=Time.now)  # time of the image, not of publishing


class ICloudCover(Interface, metaclass=ABCMeta):
    """The module estimates cloud cover, e.g. from an all-sky camera."""

    __module__ = "pyobs.interfaces"

    state = CloudCoverState

    @abstractmethod
    async def get_cloud_cover(self, alt: float, az: float, radius: float = 0.0, **kwargs: Any) -> float | None:
        """Return the cloud fraction within a circle on the sky.

        Args:
            alt: Altitude of the circle's centre in degrees.
            az: Azimuth of the circle's centre in degrees.
            radius: Radius of the circle in degrees. 0 means a single point.

        Returns:
            Cloud fraction (0 clear, 1 overcast), or None if there is no recent result or too little usable data
            in the area.

        Raises:
            InvalidArgumentError: If alt is outside [-90, 90] or radius is negative.
        """
        ...


__all__ = ["ICloudCover", "CloudCoverState"]
