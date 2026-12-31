from __future__ import annotations

import asyncio
import logging
import pickle
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Sequence
from contextlib import aclosing
from typing import TYPE_CHECKING, Any

import astropy.units as u
import numpy as np
from astropy.time import TimeDelta

from pyobs.object import Object
from pyobs.robotic.instruments import InstrumentCapabilities
from pyobs.robotic.storage.observationarchive import ObservationArchive
from pyobs.utils.time import Time

from . import DataProvider
from ._process import run_in_process
from .constraints import Constraint
from .observationarchiveevolution import ObservationArchiveEvolution
from .observingperiod import ObservingMode
from .taskscheduler import TaskScheduler

if TYPE_CHECKING:
    from pyobs.robotic import Observation, Project, Task

    from .targets import Target


log = logging.getLogger(__name__)

# (index of task, start, end, priority, target) of a scheduled task, as sent back from the scheduler process
ScheduledTask = tuple[int, Time, Time, float | None, "Target | None"]


class OnDemandScheduler(TaskScheduler):
    """Scheduler based on merits."""

    def __init__(
        self,
        twilight: str = "astronomical",
        observation_archive: ObservationArchive | dict[str, Any] | None = None,
        constraints: list[Constraint] | list[dict[str, Any]] | None = None,
        mode: ObservingMode = "night",
        **kwargs: Any,
    ):
        """Initialize a new scheduler.

        Args:
            twilight: astronomical or nautical
            mode: history reset cycle: night (sunrise) or solar day (sunset).
        """
        if mode not in ("day", "night"):
            raise ValueError("Observing mode must be 'day' or 'night'.")
        self._mode: ObservingMode = mode
        Object.__init__(self, **kwargs)

        # get obs archive
        self._obs_archive = (
            self.add_child_object(observation_archive, ObservationArchive) if observation_archive is not None else None
        )

        # store
        self._twilight = twilight
        self._abort: asyncio.Event = asyncio.Event()

        # times in which no task may run, set by calculate()
        self._blocked: list[tuple[Time, Time]] = []

        # global constraints
        constraints = constraints or []
        self._global_constraints: list[Constraint] = [Constraint.create(self, c) for c in constraints]

    async def schedule(
        self,
        tasks: list[Task],
        projects: list[Project],
        start: Time,
        end: Time,
        instrument_capabilities: InstrumentCapabilities | None = None,
        blocked: Sequence[tuple[Time, Time]] = (),
    ) -> AsyncGenerator[Observation, None]:
        from pyobs.robotic import Observation

        if self._observer is None:
            raise RuntimeError("No observer given.")

        # clear abort event for this run
        self._abort.clear()

        # leave out tasks that cannot be sent to the process
        pickled = {i: p for i, task in enumerate(tasks) if (p := await self._pickle_task(task)) is not None}

        archive = ObservationArchiveEvolution(self._observer, self._obs_archive, mode=self._mode)
        data = DataProvider(self._observer, archive)

        # prefetch historical observations here, since the process has no access to the archive, and
        # freeze to prevent any lazy archive fetches
        night = data.night(start)
        await data.archive.prefetch([tasks[i] for i in pickled], start, night)
        data.archive.freeze()

        # calculate schedule in separate process
        process = run_in_process(
            _calculate_in_process,
            type(self),
            {"twilight": self._twilight, "mode": self._mode, "constraints": self._global_constraints},
            pickled,
            projects,
            start,
            end,
            data,
            instrument_capabilities,
            list(blocked),
            abort=self._abort,
        )
        async with aclosing(process) as scheduled_tasks:
            async for index, task_start, task_end, priority, target in scheduled_tasks:
                yield Observation(task=tasks[index], start=task_start, end=task_end, priority=priority, target=target)

    @staticmethod
    async def _pickle_task(task: Task) -> bytes | None:
        """Prepares a task for the scheduler process, returns None if that's not possible."""
        try:
            if task.static_target is not None:
                await task.static_target.prepare()
            return pickle.dumps(task)
        except Exception as e:
            log.error("Cannot schedule task %s (%s), skipping it: %s: %s", task.name, task.id, type(e).__name__, e)
            return None

    async def calculate(
        self,
        tasks: list[Task],
        projects: list[Project],
        start: Time,
        end: Time,
        data: DataProvider,
        instrument_capabilities: InstrumentCapabilities | None = None,
        blocked: Sequence[tuple[Time, Time]] = (),
    ) -> AsyncIterator[Observation]:
        """Calculates the schedule. Blocks the event loop, so schedule() runs it in another process."""
        self._blocked = list(blocked)
        projects_dict = {project.code: project for project in projects}

        # schedule from start to end
        async for task in self.schedule_in_interval(
            tasks, projects_dict, start, end, data, instrument_capabilities=instrument_capabilities
        ):
            # evolve archive -- night is keyed by the task's own scheduled time, not "now", since
            # a run can schedule up to schedule_range ahead into a different night (see
            # ObservationArchiveEvolution.evolve()'s docstring/comment for why)
            await data.archive.evolve(task, data.night(task.start))

            # yield to caller
            yield task

    async def abort(self) -> None:
        self._abort.set()

    async def schedule_in_interval(
        self,
        tasks: list[Task],
        projects: dict[str, Project],
        start: Time,
        end: Time,
        data: DataProvider,
        step: float = 300,
        instrument_capabilities: InstrumentCapabilities | None = None,
    ) -> AsyncIterator[Observation]:
        time = start
        while time < end:
            # continue right after a blocked time
            blocked_until = [b_end for b_start, b_end in self._blocked if b_start <= time < b_end]
            if blocked_until:
                time = max(blocked_until)
                continue

            latest_end = start

            # reset resolved targets for each new time slot
            for task in tasks:
                task.reset_resolved_target()

            # schedule first in this interval, could be one or two
            async for scheduled_task in self.schedule_first_in_interval(
                tasks, projects, time, end, data, instrument_capabilities=instrument_capabilities  # type: ignore[arg-type]
            ):
                # yield it to caller
                yield scheduled_task

                # check end
                if scheduled_task.end > latest_end:
                    latest_end = scheduled_task.end

            if latest_end == start:
                # no task found, try 5 minutes later
                time += TimeDelta(step * u.second)
            else:
                # set new time from scheduled task
                time = latest_end

    async def schedule_first_in_interval(
        self,
        tasks: list[Task],
        projects: dict[str, Project],
        start: Time,
        end: Time,
        data: DataProvider,
        step: float = 300,
        instrument_capabilities: InstrumentCapabilities | None = None,
    ) -> AsyncIterator[Observation]:
        # find current best task
        task, merit = await self.find_next_best_task(
            tasks, projects, start, end, data, instrument_capabilities=instrument_capabilities
        )

        if task is not None and merit is not None:
            # check, whether there is another task within its duration that  will have a higher merit
            better_task, better_time, better_merit = await self.check_for_better_task(
                task,
                projects,
                merit,
                tasks,
                start,
                end,
                data,
                step=step,
                instrument_capabilities=instrument_capabilities,
            )

            if better_task is not None and better_time is not None and better_merit is not None:
                # can we maybe postpone the better task to run both?
                postpone_time = await self.can_postpone_task(
                    task,
                    projects,
                    better_task,
                    better_merit,
                    start,
                    end,
                    data,
                    instrument_capabilities=instrument_capabilities,
                )
                if postpone_time is not None:
                    # yes, we can! schedule both
                    yield self.create_scheduled_task(
                        task, merit, start, instrument_capabilities=instrument_capabilities
                    )
                    yield self.create_scheduled_task(
                        better_task, better_merit, postpone_time, instrument_capabilities=instrument_capabilities
                    )
                else:
                    # just schedule better_task
                    yield self.create_scheduled_task(
                        better_task, better_merit, better_time, instrument_capabilities=instrument_capabilities
                    )

                    # and find other tasks for in between, new end time is better_time
                    async for between_task in self.schedule_in_interval(
                        tasks, projects, start, better_time, data, instrument_capabilities=instrument_capabilities
                    ):
                        yield between_task

            else:
                # this seems to be the best task for now, schedule it
                yield self.create_scheduled_task(task, merit, start, instrument_capabilities=instrument_capabilities)

    def create_scheduled_task(
        self, task: Task, merit: float, time: Time, instrument_capabilities: InstrumentCapabilities | None = None
    ) -> Observation:
        from pyobs.robotic import Observation

        return Observation(
            task=task,
            start=time,
            end=time
            + TimeDelta(task.estimate_duration(time=time, instrument_capabilities=instrument_capabilities) * u.second),
            priority=merit,
            target=task.target,
        )

    def _is_blocked(self, start: Time, end: Time) -> bool:
        """Whether a task with the given times would run in a blocked time."""
        return any(start < b_end and end > b_start for b_start, b_end in self._blocked)

    async def evaluate_constraints(self, task: Task, start: Time, end: Time, data: DataProvider) -> bool:
        """Loops all constraints. If any evaluates to False, return False. Otherwise, return True.

        All constraints are evaluated at the start time, those with check_end set also at the end time.

        Args:
            task: Task to evaluate.
            start: Start time of the task.
            end: End time of the task.
            data: Data provider.

        Returns:
            True if all constraints evaluate True, False otherwise.
        """
        for constraint in self._global_constraints + task.constraints:
            if not await constraint(start, task, data):
                return False
            if constraint.check_end and not await constraint(end, task, data):
                return False
        return True

    async def evaluate_merits(self, task: Task, start: Time, end: Time, data: DataProvider) -> float:
        """Loop all merits, evaluate them and multiply the results. If any evaluates to 0, abort and return 0.

        Args:
            task: Task to evaluate.
            start: Start time.
            end: End time.
            data: Data provider.

        Returns:
            The final merit for this task.
        """

        # loop merits
        total_merit = 1.0
        for merit in task.merits:
            total_merit *= await merit(start, task, data)

            # if zero, abort and return it
            if total_merit == 0.0:
                return 0.0

        # done
        return total_merit

    async def evaluate_constraints_and_merits(
        self,
        tasks: list[Task],
        projects: dict[str, Project],
        start: Time,
        end: Time,
        data: DataProvider,
        instrument_capabilities: InstrumentCapabilities | None = None,
    ) -> list[float]:
        # evaluate all merit functions at given time
        merits: list[float] = []
        for task in tasks:
            # resolve dynamic target — skip task if no valid target found
            if not await task.resolve_target(start, task, data):
                merits.append(0.0)
                continue

            # evaluate constraints, over the time the task itself would take
            task_end = start + TimeDelta(
                task.estimate_duration(time=start, instrument_capabilities=instrument_capabilities) * u.second
            )
            if self._is_blocked(start, task_end):
                merit = 0.0
            elif await self.evaluate_constraints(task, start, task_end, data):
                # now we can evaluate the merits
                if task_end > end:
                    # if task is too long for the given slot, we evaluate its merits to zero
                    merit = 0.0

                elif len(task.merits) == 0:
                    # no merits? evaluate to 1
                    merit = 1.0

                else:
                    merit = await self.evaluate_merits(task, start, end, data)

            else:
                # some constraint failed...
                merit = 0.0

            # multiply with priorities
            if task.priority is not None:
                merit *= task.priority
            if task.project in projects:
                project = projects[task.project]
                if project.priority is not None:
                    merit *= project.priority

            # store it
            merits.append(merit)

        return merits

    async def find_next_best_task(
        self,
        tasks: list[Task],
        projects: dict[str, Project],
        start: Time,
        end: Time,
        data: DataProvider,
        instrument_capabilities: InstrumentCapabilities | None = None,
    ) -> tuple[Task | None, float]:

        # nothing to choose from
        if len(tasks) == 0:
            return None, 0.0

        # evaluate all merit functions at given time
        merits = await self.evaluate_constraints_and_merits(tasks, projects, start, end, data, instrument_capabilities)

        # find max one
        idx = np.argmax(merits)
        task = tasks[idx]

        # if merit is zero, return nothing
        return None if merits[idx] == 0.0 else task, merits[idx]

    async def check_for_better_task(
        self,
        task: Task,
        projects: dict[str, Project],
        merit: float,
        tasks: list[Task],
        start: Time,
        end: Time,
        data: DataProvider,
        step: float = 300,
        instrument_capabilities: InstrumentCapabilities | None = None,
    ) -> tuple[Task | None, Time | None, float | None]:
        # exclude the already-selected task so it can't be picked as "better"
        other_tasks = [t for t in tasks if t is not task]
        t = start + TimeDelta(step * u.second)
        while t < start + TimeDelta(
            task.estimate_duration(time=start, instrument_capabilities=instrument_capabilities) * u.second
        ):
            merits = await self.evaluate_constraints_and_merits(
                other_tasks, projects, t, end, data, instrument_capabilities
            )
            for i, m in enumerate(merits):
                if m > merit:
                    return other_tasks[i], t, m
            t += TimeDelta(step * u.second)
        return None, None, None

    async def can_postpone_task(
        self,
        task: Task,
        projects: dict[str, Project],
        better_task: Task,
        better_merit: float,
        start: Time,
        end: Time,
        data: DataProvider,
        instrument_capabilities: InstrumentCapabilities | None = None,
    ) -> Time | None:
        # new start time of better_task would be after the execution of task
        better_start: Time = start + TimeDelta(
            task.estimate_duration(time=start, instrument_capabilities=instrument_capabilities) * u.second
        )

        # evaluate merit of better_task at new start time
        merit = (
            await self.evaluate_constraints_and_merits(
                [better_task], projects, better_start, end, data, instrument_capabilities
            )
        )[0]

        # if it got better, return it, otherwise return Nones
        if merit >= better_merit:
            return better_start
        else:
            return None


async def _calculate_in_process(
    emit: Callable[[ScheduledTask], None],
    scheduler_class: type[OnDemandScheduler],
    config: dict[str, Any],
    pickled_tasks: dict[int, bytes],
    projects: list[Project],
    start: Time,
    end: Time,
    data: DataProvider,
    instrument_capabilities: InstrumentCapabilities | None,
    blocked: list[tuple[Time, Time]],
) -> None:
    """Calculates the schedule, run in a separate process."""
    tasks: list[Task] = []
    indices: dict[int, int] = {}
    for index, pickled in pickled_tasks.items():
        try:
            task = pickle.loads(pickled)
        except Exception as e:
            log.error("Cannot load task #%d in scheduler process, skipping it: %s: %s", index, type(e).__name__, e)
            continue
        tasks.append(task)
        # tasks may have no or the same IDs, so identify them by object
        indices[id(task)] = index

    scheduler = scheduler_class(**config)
    async for obs in scheduler.calculate(
        tasks, projects, start, end, data, instrument_capabilities=instrument_capabilities, blocked=blocked
    ):
        emit((indices[id(obs.task)], obs.start, obs.end, obs.priority, obs.target))


__all__ = ["OnDemandScheduler"]
