from __future__ import annotations

from abc import ABCMeta, abstractmethod
from dataclasses import dataclass
from typing import Annotated, Any

from ..utils.enums import Unit
from .IAbortable import IAbortable


@dataclass
class FlatFieldCapabilities:
    """What the flat-field module is configured with, so that a scheduler does not need its own copy."""

    functions: str | dict[str, str | dict[str, str]]
    """Exposure-time function(s) of the solar altitude `h` in degrees: a single expression, a dict keyed by filter or
    binning ('1x1'), or a nested dict binning -> filter -> expression."""

    min_exptime: float
    """Minimum exposure time in seconds that the module accepts for a flat-field."""

    max_exptime: float
    """Maximum exposure time in seconds that the module accepts for a flat-field."""


class IFlatField(IAbortable, metaclass=ABCMeta):
    """The module performs flat-fielding."""

    __module__ = "pyobs.interfaces"

    capabilities = FlatFieldCapabilities

    @abstractmethod
    async def flat_field(self, count: int = 20, **kwargs: Any) -> tuple[int, Annotated[float, Unit.SECONDS]]:
        """Do a series of flat fields.

        Args:
            count: Number of images to take

        Returns:
            Number of images actually taken and total exposure time in seconds

        Raises:
            DeviceBusyError: If a flat-fielding run is already in progress.
        """
        ...


__all__ = ["IFlatField", "FlatFieldCapabilities"]
