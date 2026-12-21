from __future__ import annotations

from abc import ABCMeta, abstractmethod
from dataclasses import dataclass, field
from typing import Annotated, Any

from ..utils.enums import Unit
from ..utils.time import Time
from .IMotion import IMotion


@dataclass
class RotationState:
    """State of an :class:`IRotation`.

    Attributes:
        rotation: The angle as set by :meth:`IRotation.set_rotation`, see there for its meaning.
        position: The mechanical angle of the device, if known.
        time: Time of the state.
    """

    rotation: Annotated[float, Unit.DEGREES]
    position: Annotated[float, Unit.DEGREES] | None = None
    time: Time = field(default_factory=Time.now)


class IRotation(IMotion, metaclass=ABCMeta):
    """The module controls a device that can rotate, e.g. a field derotator or an instrument rotator.

    The angle of :meth:`set_rotation` is the rotation the client controls:

    - If the device follows the field rotation while the telescope tracks (e.g. a derotator on an alt/az
      telescope), the angle is an offset on top of the tracked orientation. Up to a fixed zero point, it is a
      change of the position angle on the sky. Such devices write it to the FITS header as ``DEROTOFF``,
      which :class:`~pyobs.mixins.ImageFitsHeaderMixin` uses for the position angle of the WCS.
    - Otherwise it is the mechanical position of the device.

    The angle stays until the next :meth:`set_rotation`, also across targets. The mechanical angle is
    published as ``position`` in the :class:`RotationState`.
    """

    __module__ = "pyobs.interfaces"

    state = RotationState

    @abstractmethod
    async def set_rotation(self, angle: Annotated[float, Unit.DEGREES], **kwargs: Any) -> None:
        """Sets the rotation angle to the given value in degrees.

        Args:
            angle: Offset on top of the tracked orientation for a device that follows the field rotation,
                otherwise the mechanical position. See :class:`IRotation`.

        Raises:
            MoveError: If the device could not be rotated.
        """
        ...


__all__ = ["IRotation", "RotationState"]
