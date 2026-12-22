from __future__ import annotations

import abc
from abc import ABCMeta
from typing import TYPE_CHECKING

from astropy.coordinates import SkyCoord

from pyobs.utils.serialization import PolymorphicBaseModel
from pyobs.utils.time import Time

if TYPE_CHECKING:
    from pyobs.robotic import Task
    from pyobs.robotic.scheduler import DataProvider


class Target(PolymorphicBaseModel, metaclass=ABCMeta):
    name: str

    async def resolve(self, time: Time, task: Task, data: DataProvider) -> Target | None:
        """For dynamic targets. Pick the best available target given current conditions."""
        return self

    @abc.abstractmethod
    def coordinates(self, time: Time) -> SkyCoord: ...

    async def prepare(self) -> None:
        """Called before every calculation of a schedule, while comm and VFS are available."""


__all__ = ["Target"]
