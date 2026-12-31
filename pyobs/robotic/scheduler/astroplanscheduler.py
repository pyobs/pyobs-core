from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncGenerator, Callable, Sequence
from contextlib import aclosing
from typing import TYPE_CHECKING, Any

import astroplan
import astropy.units as u
import numpy as np
from astroplan import FixedTarget, ObservingBlock
from astropy.time import Time as AstropyTime

from pyobs.object import Object
from pyobs.robotic.instruments import InstrumentCapabilities
from pyobs.utils.time import Time

from ._process import run_in_process
from .targets import SiderealTarget
from .taskscheduler import TaskScheduler

if TYPE_CHECKING:
    from pyobs.robotic import Observation, ObservationList, Project, Task

log = logging.getLogger(__name__)

# (task id, start, end) of a scheduled block, as sent back from the scheduler process
ScheduledBlock = tuple[Any, AstropyTime, AstropyTime]


# time resolution of astroplan's scheduler
_TIME_RESOLUTION = 20 * u.second


class _NotBlockedConstraint(astroplan.Constraint):  # type: ignore[misc]
    """Astroplan constraint that is not fulfilled in any time slot touching one of the blocked times."""

    def __init__(self, blocked: Sequence[tuple[Time, Time]]):
        self.blocked = list(blocked)

    def compute_constraint(self, times: AstropyTime, observer: Any, targets: Any) -> Any:
        mask = np.ones(times.shape, dtype=bool)
        for start, end in self.blocked:
            mask &= (times >= end) | (times + _TIME_RESOLUTION <= start)
        return mask


class AstroplanScheduler(TaskScheduler):
    """Scheduler based on astroplan."""

    def __init__(
        self,
        twilight: str = "astronomical",
        **kwargs: Any,
    ):
        """Initialize a new scheduler.

        Args:
            twilight: astronomical or nautical
        """
        Object.__init__(self, **kwargs)

        # store
        self._twilight = twilight
        self._lock = asyncio.Lock()
        self._abort: asyncio.Event = asyncio.Event()
        self._is_running: bool = False

    async def schedule(
        self,
        tasks: list[Task],
        projects: list[Project],
        start: Time,
        end: Time,
        instrument_capabilities: InstrumentCapabilities | None = None,
        blocked: Sequence[tuple[Time, Time]] = (),
    ) -> AsyncGenerator[Observation, None]:
        # instrument_capabilities: accepted for TaskScheduler interface consistency, unused --
        # this scheduler reads the stored Task.duration field rather than calling
        # estimate_duration() live (see specs/plans/2026-09-01-instrument-capability-duration-estimates.md
        # Non-goals).
        # is lock acquired? send abort signal
        if self._lock.locked():
            await self.abort()

        # get lock
        async with self._lock:
            # clear abort event for this run
            self._abort.clear()
            # prepare scheduler
            blocks, start, end, constraints = await self._prepare_schedule(tasks, start, end)

            if blocked:
                constraints.append(_NotBlockedConstraint(blocked))

            # schedule
            if not blocks:
                return
            scheduled_blocks = await self._schedule_blocks(blocks, start, end, constraints, self._abort)

            # convert
            scheduled_tasks = await self._convert_blocks(scheduled_blocks, tasks)

            # yield them
            for scheduled_task in scheduled_tasks:
                yield scheduled_task

            # clean up
            del blocks, constraints, scheduled_blocks, scheduled_tasks

    async def abort(self) -> None:
        self._abort.set()

    async def _prepare_schedule(
        self, tasks: list[Task], start: Time, end: Time
    ) -> tuple[list[ObservingBlock], Time, Time, list[Any]]:
        """TaskSchedule blocks."""
        from pyobs.robotic.scheduler.dataprovider import DataProvider

        data = DataProvider(self.observer)

        # only global constraint is the night
        if self._twilight == "astronomical":
            constraints = [astroplan.AtNightConstraint.twilight_astronomical()]
        elif self._twilight == "nautical":
            constraints = [astroplan.AtNightConstraint.twilight_nautical()]
        else:
            raise ValueError("Unknown twilight type.")

        # create blocks from tasks
        blocks: list[ObservingBlock] = []
        for task in tasks:
            # resolve dynamic target
            if not await task.resolve_target(start, task, data):
                log.warning("Could not resolve target for task '%s', skipping.", task.name)
                continue

            target = task.target
            if not isinstance(target, SiderealTarget):
                log.warning("Non-sidereal targets not supported.")
                continue

            priority = (1000.0 - task.priority) if task.priority is not None else 1000.0
            if priority < 0:
                priority = 0

            blocks.append(
                ObservingBlock(
                    FixedTarget(target.coord, name=target.name),
                    task.duration * u.second,
                    priority,
                    constraints=[c.to_astroplan() for c in task.constraints] if task.constraints else None,
                    # no task in configuration: scheduled blocks are pickled back from the worker process,
                    # and tasks reference unpicklable comm proxies; _convert_blocks matches by name instead
                    name=task.id,
                )
            )

        # return all
        return blocks, start, end, constraints

    async def _schedule_blocks(
        self, blocks: list[ObservingBlock], start: Time, end: Time, constraints: list[Any], abort: asyncio.Event
    ) -> list[ScheduledBlock]:

        # run actual scheduler in separate process and wait for it
        scheduled_blocks: list[ScheduledBlock] = []
        process = run_in_process(self._schedule_process, blocks, start, end, constraints, self.observer, abort=abort)
        async with aclosing(process) as results:
            async for result in results:
                scheduled_blocks = result
        return scheduled_blocks

    @staticmethod
    def _schedule_process(
        emit: Callable[[list[ScheduledBlock]], None],
        blocks: list[ObservingBlock],
        start: Time,
        end: Time,
        constraints: list[Any],
        observer: Any,
    ) -> None:
        """Actually do the scheduling, run in a separate process.

        Only plain (name, start, end) tuples are sent back, since the result is pickled and blocks may
        reference objects that can't be pickled.
        """

        # log it
        log.info("Calculating schedule for %d schedulable block(s) starting at %s...", len(blocks), start)

        # we don't need any transitions
        transitioner = astroplan.Transitioner()

        # create scheduler
        scheduler = astroplan.PriorityScheduler(
            constraints, observer, transitioner=transitioner, time_resolution=_TIME_RESOLUTION
        )

        # run scheduler
        logging.disable(logging.WARNING)
        try:
            time_range = astroplan.Schedule(start, end)
            schedule = scheduler(blocks, time_range)
        finally:
            logging.disable(logging.NOTSET)

        # send scheduled blocks
        emit([(b.name, b.start_time, b.end_time) for b in schedule.scheduled_blocks])

    async def _convert_blocks(self, blocks: list[ScheduledBlock], tasks: list[Task]) -> ObservationList:
        from pyobs.robotic import Observation, ObservationList

        scheduled_tasks = ObservationList()
        for task_id, block_start, block_end in blocks:
            # find task
            for task in tasks:
                if task.id == task_id:
                    break
            else:
                raise ValueError(f"Could not find task with id '{task_id}'")

            # create scheduled task
            scheduled_tasks.append(Observation(task=task, start=block_start, end=block_end, target=task.target))

        return scheduled_tasks


__all__ = ["AstroplanScheduler"]
