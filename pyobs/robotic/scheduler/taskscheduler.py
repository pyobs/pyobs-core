from __future__ import annotations

import abc
import logging
from collections.abc import AsyncGenerator, Sequence
from typing import TYPE_CHECKING

from pyobs.object import Object
from pyobs.robotic.instruments import InstrumentCapabilities
from pyobs.utils.time import Time

if TYPE_CHECKING:
    from pyobs.robotic import Observation, Project, Task

log = logging.getLogger(__name__)


class TaskScheduler(Object, metaclass=abc.ABCMeta):
    """Abstract base class for tasks scheduler."""

    @abc.abstractmethod
    async def schedule(
        self,
        tasks: list[Task],
        projects: list[Project],
        start: Time,
        end: Time,
        instrument_capabilities: InstrumentCapabilities | None = None,
        blocked: Sequence[tuple[Time, Time]] = (),
    ) -> AsyncGenerator[Observation, None]:
        """Calculates a schedule.

        Args:
            tasks: Tasks to schedule.
            projects: Projects of the tasks.
            start: Start of the schedule.
            end: End of the schedule.
            instrument_capabilities: Data for estimating durations.
            blocked: Times (start, end) in which no task may run, e.g. because of reservations.
        """
        # if we don't yield once here, mypy doesn't like this, see:
        # https://github.com/python/mypy/issues/5385
        # https://github.com/python/mypy/issues/5070
        yield Observation(task=tasks[0], start=start, end=end)

    @abc.abstractmethod
    async def abort(self) -> None: ...


__all__ = ["TaskScheduler"]
