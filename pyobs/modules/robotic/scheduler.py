from __future__ import annotations

import asyncio
import inspect
import json
import logging
import time
from contextlib import aclosing
from typing import Any

import astropy.units as u
from astropy.time import TimeDelta

from pyobs.events import (
    Event,
    GoodWeatherEvent,
    TaskFailedEvent,
    TaskFinishedEvent,
    TaskSkippedEvent,
    TaskStartedEvent,
)
from pyobs.interfaces import IRoboticScheduler, IRunnable, IRunning, RoboticTask, SchedulerState
from pyobs.interfaces.IRunning import RunningState
from pyobs.modules import Module
from pyobs.object import get_class_from_string
from pyobs.robotic import (
    ObservationArchive,
    ObservationList,
    ObservationState,
    Project,
    Reservation,
    Task,
    TaskArchive,
)
from pyobs.robotic.scheduler import TaskScheduler
from pyobs.utils.time import Time

log = logging.getLogger(__name__)


def _class_accepts_param(config: dict[str, Any] | Any, param_name: str) -> bool:
    """Whether the class configured in `config` (a dict with a "class" key, or an already-built
    object) declares `param_name` somewhere in its __init__ MRO.

    Used to decide whether a kwarg can be injected into a child object's config -- injecting
    unconditionally relies on the target silently absorbing it if unwanted, which no longer
    happens now that Object.__init__ forwards leftover kwargs on to object.__init__().
    """
    if isinstance(config, dict):
        if "class" not in config:
            return False
        try:
            klass = get_class_from_string(config["class"])
        except Exception:
            return False
    elif isinstance(config, type):
        klass = config
    else:
        klass = type(config)
    for cls in klass.__mro__:
        init = cls.__dict__.get("__init__")
        if init is None:
            continue
        try:
            sig = inspect.signature(init)
        except (TypeError, ValueError):
            continue
        if param_name in sig.parameters:
            return True
    return False


class Scheduler(Module, IRunnable, IRoboticScheduler):
    """Scheduler."""

    __module__ = "pyobs.modules.robotic"

    # hard ceiling on get_schedule()'s limit, regardless of what a client requests
    _MAX_SCHEDULE_LIMIT = 100

    def __init__(
        self,
        scheduler: dict[str, Any] | TaskScheduler,
        tasks: dict[str, Any] | TaskArchive,
        schedule: dict[str, Any] | ObservationArchive,
        trigger_on_task_started: bool = False,
        trigger_on_task_finished: bool = False,
        trigger_on_every_update: bool = False,
        schedule_range: float = 24.0,
        safety_time: float = 300,
        min_safety_time: float = 20,
        skip_reschedule_cooldown: float = 60.0,
        retry_delay: float = 60.0,
        **kwargs: Any,
    ):
        """Initialize a new scheduler.

        Args:
            scheduler: Scheduler to use.
            tasks: Task archive to use.
            schedule: Task schedule to use.
            trigger_on_task_started: Whether to trigger a re-calculation of schedule, when task has started.
            trigger_on_task_finishes: Whether to trigger a re-calculation of schedule, when task has finished.
            schedule_range: Number of hours to schedule into the future
            safety_time: If no ETA for next task to start exists (from current task, weather became good, etc), use
                         this time in seconds to make sure that we don't schedule for a time when the scheduler is
                         still running
            min_safety_time: Minimum safety time.
            skip_reschedule_cooldown: Minimum seconds between reschedules triggered by task-skipped events. Guards
                         against a persistently-late task (e.g. a chronically overrunning predecessor) causing a
                         skip -> reschedule -> immediately-late-again loop with no backoff.
            retry_delay: Seconds to wait before trying again, if a scheduler run failed, e.g. because the schedule
                         could not be uploaded.
        """
        Module.__init__(self, **kwargs)

        # get scheduler
        self._task_archive = self.add_child_object(tasks, TaskArchive, on_tasks_changed=self._update_schedule)
        # PortalObservationArchive's own polling loop (gated on auto_update) is the only channel
        # by which this process learns about observation-state changes written by *other*
        # processes (e.g. Mastermind marking an observation IN_PROGRESS/COMPLETED) -- it must stay
        # on, or get_schedule()/get_current_observation()/get_next_observation() never see
        # anything beyond the empty list they're constructed with. What it must NOT do is announce
        # every update at INFO: when *this* process is the one that just computed and posted the
        # schedule, _schedule_worker already logs it in detail (see _log_scheduled_task below), so
        # the poller picking up its own write ~5s later would double-log it. announce_updates=False
        # suppresses that one-line echo while leaving auto_update's poll (and the INFO log for
        # externally-driven changes like Mastermind's) intact. Other ObservationArchive
        # implementations (e.g. LcoObservationArchive) don't declare either param, so injection
        # must stay conditional, not unconditional.
        extra_schedule_kwargs: dict[str, Any] = {}
        if _class_accepts_param(schedule, "announce_updates"):
            extra_schedule_kwargs["announce_updates"] = False
        self._schedule = self.add_child_object(schedule, ObservationArchive, **extra_schedule_kwargs)
        extra_scheduler_kwargs: dict[str, Any] = {}
        if _class_accepts_param(scheduler, "observation_archive"):
            extra_scheduler_kwargs["observation_archive"] = self._schedule
        self._scheduler = self.add_child_object(scheduler, TaskScheduler, **extra_scheduler_kwargs)

        # store
        self._running = True
        self._initial_update_done = False
        self._need_update = False
        self._trigger_on_task_started = trigger_on_task_started
        self._trigger_on_task_finished = trigger_on_task_finished
        self._trigger_on_every_update = trigger_on_every_update
        self._schedule_range = schedule_range * u.hour
        self._safety_time = safety_time * u.second
        self._min_safety_time = min_safety_time * u.second
        self._skip_reschedule_cooldown = skip_reschedule_cooldown * u.second
        self._retry_delay = retry_delay

        # time to start next schedule from
        self._schedule_start: Time = Time.now()
        self._last_reschedule: Time | None = None
        self._last_skip_reschedule: Time | None = None

        # obsnum of the run that just finished: the observation archive's cache can still show it as
        # in progress (with its ETA as end) for a few seconds after the TaskFinishedEvent
        self._finished_obsnum: str | None = None

        # ID of currently running task, and current (or last if finished) block
        self._current_task_id = None
        self._last_task_id = None

        # tasks
        self._tasks: list[Task] = []
        self._projects: list[Project] = []
        self._reservations: list[Reservation] | None = []

        # update threads
        self.add_background_task(self._schedule_worker)

    async def open(self) -> None:
        """Open module."""
        await Module.open(self)

        # subscribe to events
        if self._comm:
            await self.comm.register_event(TaskStartedEvent, self._on_task_started)
            await self.comm.register_event(TaskFinishedEvent, self._on_task_finished)
            await self.comm.register_event(TaskFailedEvent, self._on_task_finished)
            await self.comm.register_event(TaskSkippedEvent, self._on_task_skipped)
            await self.comm.register_event(GoodWeatherEvent, self._on_good_weather)

        await self.comm.set_state(IRunning, RunningState(running=self._running))
        await self.comm.set_state(IRoboticScheduler, SchedulerState(last_reschedule=self._last_reschedule))

    async def start(self, **kwargs: Any) -> None:
        """Start scheduler."""
        self._running = True
        await self.comm.set_state(IRunning, RunningState(running=self._running))
        await self.comm.set_state(IRoboticScheduler, SchedulerState(last_reschedule=self._last_reschedule))

    async def stop(self, **kwargs: Any) -> None:
        """Stop scheduler."""
        self._running = False
        await self.comm.set_state(IRunning, RunningState(running=self._running))
        await self.comm.set_state(IRoboticScheduler, SchedulerState(last_reschedule=self._last_reschedule))

    async def _update_schedule(self) -> None:
        # get schedulable tasks and sort them
        log.info("Found update in schedulable block, downloading them...")
        tasks = sorted(
            await self._task_archive.get_schedulable_tasks(),
            key=lambda x: json.dumps(x.id, sort_keys=True),
        )
        log.info("Downloaded %d schedulable tasks(s).", len(tasks))

        # download projects -- keep the old list around long enough to diff against below,
        # mirroring self._tasks (only overwritten once need_update has been decided)
        old_projects = self._projects
        projects = await self._task_archive.get_projects()
        projects_changed = {p.code: p.model_dump() for p in projects} != {p.code: p.model_dump() for p in old_projects}

        # reservations
        reservations = self._task_archive.get_reservations()
        reservations_changed = self._blocked_times(reservations) != self._blocked_times(self._reservations)

        # compare new and old lists, both by ID (removed/added) and by content (changed, same ID)
        removed, added = self._compare_task_lists(self._tasks, tasks)
        changed = self._changed_task_ids(self._tasks, tasks)

        # schedule update? Never reset self._need_update here, something else may have requested an update as well
        need_update = True

        # no changes at all?
        if (
            not self._trigger_on_every_update
            and len(removed) == 0
            and len(added) == 0
            and len(changed) == 0
            and not projects_changed
            and not reservations_changed
        ):
            # no need to re-schedule
            log.info("No change in list of blocks detected.")
            need_update = False

        # has only the current block been removed, with nothing else changed?
        log.info("Removed: %d, added: %d, changed: %d", len(removed), len(added), len(changed))
        if len(removed) == 1:
            log.info(
                "Found 1 removed block with ID %s. Last task ID was %s, current is %s.",
                removed[0],
                str(self._last_task_id),
                str(self._current_task_id),
            )
        if (
            len(removed) == 1
            and len(added) == 0
            and len(changed) == 0
            and not projects_changed
            and not reservations_changed
            and removed[0] == self._last_task_id
        ):
            # no need to re-schedule
            log.info("Only one removed block detected, which is the one currently running.")
            need_update = False

        # store blocks
        self._tasks = tasks
        self._projects = projects
        self._reservations = reservations

        # schedule update
        if need_update:
            log.info("Triggering scheduler run...")
            await self._request_update()

        # remember now
        self._initial_update_done = True

    @staticmethod
    def _blocked_times(reservations: list[Reservation] | None) -> list[tuple[Time, Time]] | None:
        """Times that have to be kept free from now on, None if the reservations are not known yet."""
        if reservations is None:
            return None
        now = Time.now()
        return [(Time(r.blocked_start), Time(r.blocked_end)) for r in reservations if r.blocked_end > now]

    @staticmethod
    def _compare_task_lists(tasks1: list[Task], tasks2: list[Task]) -> tuple[list[Any], list[Any]]:
        """Compares two lists of tasks and returns two lists, containing those that are missing in list 1
        and list 2, respectively.

        Args:
            tasks1: First list of tasks.
            tasks2: Second list of tasks.

        Returns:
            (tuple): Tuple containing:
                unique1:  Blocks that exist in tasks1, but not in tasks2.
                unique2:  Blocks that exist in tasks2, but not in tasks1.
        """

        # get dictionaries with block ids
        ids1 = {t.id: t for t in tasks1}
        ids2 = {t.id: t for t in tasks2}

        # find elements in ids1 that are missing in ids2 and vice versa
        additional1 = list(set(ids1.keys()).difference(ids2.keys()))
        additional2 = list(set(ids2.keys()).difference(ids1.keys()))

        return sorted(additional1), sorted(additional2)  # type: ignore[type-var]

    @staticmethod
    def _changed_task_ids(tasks1: list[Task], tasks2: list[Task]) -> set[Any]:
        """IDs present in both lists whose task content differs between them.

        Comparison is via ``model_dump()``, not pydantic ``==``:
        ``Task.__eq__`` also compares runtime-only ``PrivateAttr``s (e.g. ``_cant_run_reason`` set
        by ``can_run()``, or ``_resolved_target`` set while scheduling), which would make a task
        that has merely been scheduled/run look "changed" on the next poll. ``model_dump()``
        excludes private attributes by construction. Portal-only fields such as ``updated_at`` never
        reach the model (`validate_portal_payload` drops them), so what's left (priority, duration,
        script, ...) are the fields that actually matter for scheduling.
        """
        by_id1 = {t.id: t for t in tasks1}
        by_id2 = {t.id: t for t in tasks2}
        common = set(by_id1).intersection(by_id2)
        return {i for i in common if by_id1[i].model_dump() != by_id2[i].model_dump()}

    async def _schedule_worker(self) -> None:
        await asyncio.sleep(5)

        # run forever
        while True:
            # need update?
            if self._need_update and self._initial_update_done:
                # reset need for update
                self._need_update = False

                # times to keep free. The current schedule stays until they are known, which triggers a new update.
                blocked = self._blocked_times(self._task_archive.get_reservations())
                if blocked is None:
                    log.warning("Reservations are not known yet, not calculating a schedule.")
                    await asyncio.sleep(1)
                    continue

                try:
                    # start time
                    start_time = time.time()

                    # schedule start must be at least safety_time in the future
                    start = self._schedule_start
                    if start - Time.now() < self._safety_time:
                        start = Time.now() + TimeDelta(self._safety_time)

                    # do we have an observation running? Mastermind overwrites its end with the ETA, so plan
                    # after it. An end in the past means a stale or overrun observation: ignore it, never
                    # plan before now + safety_time.
                    running_obs = await self._schedule.get_current_observation(self._task_archive)
                    if (
                        running_obs is not None
                        and self._finished_obsnum is not None
                        and running_obs.obsnum == self._finished_obsnum
                    ):
                        log.info("Observation %s has already finished, ignoring it.", running_obs.obsnum)
                        running_obs = None
                    if running_obs is not None and running_obs.end > start:
                        log.info("Observation is running until %s, scheduling after it.", running_obs.end.isot)
                        start = Time(running_obs.end)
                    end = start + TimeDelta(self._schedule_range)

                    # clear future schedule
                    await self._schedule.clear_schedule(start)

                    # schedule
                    scheduled_tasks = ObservationList()
                    first = True
                    instrument_capabilities = self._task_archive.get_instrument_capabilities()

                    # schedule() resets an earlier abort, so don't even start if an update was requested by now
                    if self._need_update:
                        continue
                    # only given if necessary, so that schedulers without support for it work without reservations
                    extra: dict[str, Any] = {"blocked": blocked} if blocked else {}
                    schedule = self._scheduler.schedule(
                        self._tasks,
                        self._projects,
                        start,
                        end,
                        instrument_capabilities=instrument_capabilities,
                        **extra,
                    )
                    async with aclosing(schedule):
                        async for scheduled_task in schedule:
                            # remember for later
                            scheduled_tasks.append(scheduled_task)

                            if self._need_update:
                                log.info("Not using scheduler results, since update was requested.")
                                break

                            # on first task, we have to clear the schedule
                            if first:
                                first = False
                                log.info("Finished calculating next task:")
                                self._log_scheduled_task(ObservationList([scheduled_task]))

                                # set new safety_time as duration + 20%, but at least _min_safety_time
                                self._safety_time = max(
                                    (time.time() - start_time) * 1.2 * u.second, self._min_safety_time
                                )

                                # submit it
                                await self._schedule.add_observations(ObservationList([scheduled_task]))

                    if self._need_update:
                        log.info("Not using scheduler results, since update was requested.")
                        continue

                    # log it
                    log.info("Finished calculating schedule for %d block(s):", len(scheduled_tasks))
                    self._log_scheduled_task(scheduled_tasks)
                    log.info("Done.")

                    # submit it
                    await self._schedule.add_observations(scheduled_tasks[1:])

                    # clean up
                    del scheduled_tasks

                    # record + publish
                    self._last_reschedule = Time.now()
                    await self.comm.set_state(IRoboticScheduler, SchedulerState(last_reschedule=self._last_reschedule))

                except Exception:
                    # the old schedule may already be cleared and the new one incomplete, so always try again
                    log.exception(
                        "Could not calculate or upload schedule, trying again in %d seconds.", self._retry_delay
                    )
                    self._need_update = True
                    await asyncio.sleep(self._retry_delay)

            # sleep a little
            await asyncio.sleep(1)

    def _log_scheduled_task(self, scheduled_tasks: ObservationList) -> None:
        try:
            observer = self._scheduler.observer
        except AttributeError:
            observer = None
        for scheduled_task in scheduled_tasks:
            msg = f"  - {scheduled_task.start.strftime('%H:%M:%S')} to {scheduled_task.end.strftime('%H:%M:%S')}: "
            msg += f"{scheduled_task.task.name} ({scheduled_task.task.id}"
            if scheduled_task.priority is not None:
                msg += f", priority: {scheduled_task.priority}"
            msg += ")"
            if scheduled_task.target is not None and observer is not None:
                start = Time(scheduled_task.start)
                altaz = observer.altaz(start, scheduled_task.target.coordinates(start))
                msg += f" [{scheduled_task.target.name}: alt={altaz.alt.degree:.1f}°, airmass={float(altaz.secz):.2f}]"
            log.info(msg)

    async def run(self, **kwargs: Any) -> None:
        """Trigger a re-schedule."""
        await self._request_update()

    async def get_schedule(self, limit: int = 20, **kwargs: Any) -> list[RoboticTask]:
        """Return the upcoming (pending/in-progress) schedule, most imminent first.

        Args:
            limit: Maximum number of entries to return.

        Returns:
            Up to `limit` scheduled tasks, capped at `_MAX_SCHEDULE_LIMIT` regardless of what's
            requested.

        Raises:
            ValueError: If limit is negative.
        """
        if limit < 0:
            raise ValueError("limit must be >= 0.")
        limit = min(limit, self._MAX_SCHEDULE_LIMIT)

        schedule = await self._schedule.get_schedule()
        pending = sorted(
            (obs for obs in schedule if obs.state in (ObservationState.PENDING, ObservationState.IN_PROGRESS)),
            key=lambda obs: obs.start,
        )

        tasks = []
        for obs in pending[:limit]:
            # PortalObservationArchive.get_schedule() (unlike get_next_observation /
            # get_current_observation) returns observations with `task` as a bare FK id, not a
            # resolved Task -- fetch_task() is a no-op for backends that already store a full
            # Task (memory/filesystem/LCO).
            await obs.fetch_task(self._task_archive)
            if obs.task is None:
                log.error("Could not resolve task for observation %s, skipping.", obs.id)
                continue
            tasks.append(RoboticTask.from_observation(obs))
        return tasks

    async def _trigger_reschedule(self, start: Time) -> None:
        """Flag a reschedule for the next `_schedule_worker` iteration, starting from `start`."""
        self._schedule_start = start
        await self._request_update()

    async def _request_update(self) -> None:
        """Request a new schedule and stop a running calculation, since its result would not be used."""
        self._need_update = True
        await self._scheduler.abort()

    async def _on_task_started(self, event: Event, sender: str) -> bool:
        """Re-schedule when task has started and we can predict its end.

        Args:
            event: The task started event.
            sender: Who sent it.
        """
        if not isinstance(event, TaskStartedEvent):
            return False

        # store it
        self._current_task_id = event.id
        self._last_task_id = event.id
        self._finished_obsnum = None

        # trigger?
        if self._trigger_on_task_started:
            # get ETA in minutes
            eta = (event.eta - Time.now()).sec / 60 if event.eta is not None else 0.0
            log.info("Received task started event with ETA of %.0f minutes, triggering new scheduler run...", eta)
            await self._trigger_reschedule(event.eta if event.eta is not None else Time.now())

        return True

    async def _on_task_finished(self, event: Event, sender: str) -> bool:
        """Reset current task, when it has finished or failed.

        Args:
            event: The task finished or failed event.
            sender: Who sent it.
        """
        if not isinstance(event, TaskFinishedEvent | TaskFailedEvent):
            return False

        # reset current task
        self._current_task_id = None
        self._finished_obsnum = event.obsnum

        # trigger?
        if self._trigger_on_task_finished:
            # get ETA in minutes
            log.info("Received task finished event, triggering new scheduler run...")
            await self._trigger_reschedule(Time.now())

        return True

    async def _on_task_skipped(self, event: Event, sender: str) -> bool:
        """Re-schedule when a task's start window was skipped as too late.

        Unconditional (no ``trigger_on_task_skipped`` flag, unlike started/finished): the event
        only fires when a window was actually lost and the remedy is always a recompute.

        Rate-limited by ``skip_reschedule_cooldown``: a persistently-late cause (e.g. a
        chronically overrunning predecessor task) would otherwise make every freshly-recomputed
        window immediately late again, triggering a reschedule on every ~10s Mastermind poll.

        Args:
            event: The task skipped event.
            sender: Who sent it.
        """
        if not isinstance(event, TaskSkippedEvent):
            return False

        now = Time.now()
        if self._last_skip_reschedule is not None and now - self._last_skip_reschedule < self._skip_reschedule_cooldown:
            log.info("Received task skipped event (%s), still in cooldown, not re-triggering.", event.reason)
            return True

        log.info("Received task skipped event (%s), triggering new scheduler run...", event.reason)
        self._last_skip_reschedule = now
        await self._trigger_reschedule(now)
        return True

    async def _on_good_weather(self, event: Event, sender: str) -> bool:
        """Re-schedule on incoming good weather event.

        Args:
            event: The good weather event.
            sender: Who sent it.
        """
        if not isinstance(event, GoodWeatherEvent):
            return False

        # get ETA in minutes
        eta = (event.eta - Time.now()).sec / 60 if event.eta is not None else 0.0
        log.info("Received good weather event with ETA of %.0f minutes, triggering new scheduler run...", eta)
        await self._trigger_reschedule(event.eta if event.eta is not None else Time.now())
        return True

    async def abort(self, **kwargs: Any) -> None:
        pass


__all__ = ["Scheduler"]
