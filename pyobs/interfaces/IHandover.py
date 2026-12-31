from __future__ import annotations

from abc import ABCMeta, abstractmethod
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Annotated, Any

from ..utils.enums import Unit
from ..utils.time import Time
from .interface import Interface


class HandoverStatus(StrEnum):
    """Where the devices are between pyobs and somebody else."""

    IN_SERVICE = "in_service"
    """pyobs uses the devices."""
    RELEASING = "releasing"
    """On the way out: waiting for devices to be idle, warming up, stopping. Also if something is unknown."""
    RELEASED = "released"
    """All modules are stopped, the devices can be used otherwise or unplugged."""
    RETURNING = "returning"
    """On the way back: starting modules, cooling down, starting the robot."""


class HandoverDeviceStatus(StrEnum):
    """What a single device is doing, or what it is waited for."""

    RUNNING = "running"
    BUSY = "busy"
    WARMING_UP = "warming_up"
    STOPPING = "stopping"
    STOPPED = "stopped"
    STOPPED_COLD = "stopped_cold"
    """The module is gone, but its cooler was still on when last seen."""
    DEACTIVATED = "deactivated"
    """Stopped, and will not be started."""
    STARTING = "starting"
    COOLING_DOWN = "cooling_down"
    READY = "ready"
    UNKNOWN = "unknown"


@dataclass
class HandoverDevice:
    name: str
    status: HandoverDeviceStatus
    temperature: Annotated[float, Unit.CELSIUS] | None = None
    """Last known temperature, also after the module has been stopped."""
    temperature_time: Time | None = None
    message: str | None = None


@dataclass
class HandoverState:
    status: HandoverStatus
    safe: bool
    """Whether the devices can be unplugged. Only valid while ``time`` is recent, the module publishes regularly."""
    devices: list[HandoverDevice] = field(default_factory=list)
    message: str | None = None
    next_start: Time | None = None
    """When the devices will be released automatically, None if nothing is planned."""
    time: Time = field(default_factory=Time.now)


class IHandover(Interface, metaclass=ABCMeta):
    """The module takes devices out of service, e.g. to unplug them, and brings them back."""

    __module__ = "pyobs.interfaces"

    state = HandoverState

    @abstractmethod
    async def hand_over(self, **kwargs: Any) -> None:
        """Take the devices out of service. Returns at once, the state shows the progress."""
        ...

    @abstractmethod
    async def take_back(self, **kwargs: Any) -> None:
        """Bring the devices back into service, and start the robot afterwards if there is one.

        Only call this after somebody has made sure that the devices are connected and nothing is in the way of the
        telescope. Returns at once, the state shows the progress.

        Raises:
            GeneralError: If the devices are in service already.
        """
        ...


__all__ = ["HandoverDevice", "HandoverDeviceStatus", "HandoverState", "HandoverStatus", "IHandover"]
