from __future__ import annotations

from abc import ABCMeta, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from ..utils.time import Time
from .interface import Interface


@dataclass
class GainDevice:
    """One gain of a camera, e.g. one of the two converters of a dual-gain sensor."""

    label: str  # e.g. "high" or "low"
    values: list[float] = field(default_factory=list)  # allowed gain values


@dataclass
class GainCapabilities:
    """The gains of a camera. A module that publishes no capabilities has one gain, device 0."""

    devices: list[GainDevice] = field(default_factory=list)  # list index = device index


@dataclass
class GainState:
    gain: float  # of device 0
    offset: float  # of device 0
    gains: list[float] = field(default_factory=list)  # gains of all devices by index, empty means device 0 only
    offsets: list[float] = field(default_factory=list)  # offsets of all devices by index, empty means device 0 only
    time: Time = field(default_factory=Time.now)


class IGain(Interface, metaclass=ABCMeta):
    """The camera supports setting of gain, to be used together with :class:`~pyobs.interfaces.ICamera`."""

    __module__ = "pyobs.interfaces"

    state = GainState
    capabilities = GainCapabilities

    @abstractmethod
    async def set_gain(self, gain: float, device: int = 0, **kwargs: Any) -> None:
        """Set the camera gain.

        A camera with more than one gain publishes a :class:`GainCapabilities` with one entry per gain, the index in
        its list is the device. Without capabilities a camera has one gain, device 0. Such a camera may also
        have one offset per gain, see :meth:`set_offset`.

        Args:
            gain: New camera gain.
            device: Index of the gain to set, 0 is the default.

        Raises:
            ValueError: If gain could not be set or the device does not exist.
        """
        ...

    @abstractmethod
    async def set_offset(self, offset: float, device: int = 0, **kwargs: Any) -> None:
        """Set the camera offset.

        A camera with more than one gain may have one offset per gain, the device is the index of the gain the offset
        belongs to. :class:`GainState` publishes them in ``offsets``.

        Args:
            offset: New camera offset.
            device: Index of the gain the offset belongs to, 0 is the default.

        Raises:
            ValueError: If offset could not be set or the device does not exist.
        """
        ...


__all__ = ["IGain", "GainState", "GainCapabilities", "GainDevice"]
