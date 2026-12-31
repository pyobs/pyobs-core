from abc import ABCMeta, abstractmethod
from collections.abc import Callable, Coroutine
from typing import Any

from pyobs.object import Object
from pyobs.robotic.instruments import InstrumentCapabilities
from pyobs.robotic.reservation import Reservation
from pyobs.robotic.task import Project, Task
from pyobs.utils.time import Time


class TaskArchive(Object, metaclass=ABCMeta):
    def __init__(self, on_tasks_changed: Callable[[], Coroutine[Any, Any, None]] | None = None, **kwargs: Any):
        Object.__init__(self, **kwargs)
        self._on_tasks_changed = on_tasks_changed

    @abstractmethod
    async def last_changed(self) -> Time | None:
        """Returns time when last time any tasks changed."""
        ...

    @abstractmethod
    async def get_projects(self) -> list[Project]:
        """Returns list of projects.

        Returns:
            List of projects.
        """
        ...

    @abstractmethod
    async def get_schedulable_tasks(self) -> list[Task]:
        """Returns list of schedulable tasks.

        Returns:
            List of schedulable tasks
        """
        ...

    @abstractmethod
    async def get_task(self, id: Any) -> Task | None:
        """Returns the task with the given ID.

        Returns:
            Task with given ID.
        """
        ...

    def get_instrument_capabilities(self) -> InstrumentCapabilities | None:
        """Planning-time instrument capability data (readout/filter-change/slew/rotate rates),
        if this backend has any. None for every backend but the portal one -- this data only
        ever exists for pyobs-portal's `instruments` app.
        """
        return None

    @property
    def has_reservations(self) -> bool:
        """Whether this archive provides reservations of the telescope."""
        return False

    def get_reservations(self) -> list[Reservation] | None:
        """Current and future reservations of the telescope.

        Returns:
            List of reservations, or None if they are not known yet. Nothing must be scheduled or started then.
        """
        return []


__all__ = ["TaskArchive"]
