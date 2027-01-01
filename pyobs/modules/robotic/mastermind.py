import asyncio
import logging
from functools import partial
from typing import Any

import astropy.units as u

from pyobs.events import BadWeatherEvent, Event, TaskFailedEvent, TaskFinishedEvent, TaskSkippedEvent, TaskStartedEvent
from pyobs.interfaces import (
    FitsHeaderEntry,
    IAutonomous,
    IFitsHeaderBefore,
    IRobotic,
    IRunning,
    RoboticState,
    RoboticTask,
)
from pyobs.interfaces.IRunning import RunningState
from pyobs.modules import Module
from pyobs.robotic import (
    Observation,
    ObservationArchive,
    ObservationState,
    Reservation,
    Task,
    TaskArchive,
    TaskRunner,
)
from pyobs.robotic.failurereason import BAD_WEATHER, LOCAL_MODE, STOPPED, TOO_LONG, failure_reason
from pyobs.robotic.scheduler.targets import Target
from pyobs.utils import exceptions as exc
from pyobs.utils.enums import ModuleState
from pyobs.utils.parallel import run_abortable
from pyobs.utils.time import Time
from pyobs.utils.versions import version_fits_headers

log = logging.getLogger(__name__)

# seconds the portal write on shutdown may take, so that an unreachable portal cannot hang the shutdown
_ABORT_TIMEOUT = 5.0

# most stale observations aborted at startup, a guard against an archive that keeps returning new ones
_MAX_STALE_SWEEP = 10

# seconds a task may run into a reservation. The schedule is only checked every few seconds, so a task planned to end
# exactly at the start of the reservation always starts a little late.
_RESERVATION_TOLERANCE = 60.0


class Mastermind(Module, IAutonomous, IRobotic, IFitsHeaderBefore):
    """Mastermind for a full robotic mode.

    If the task archive provides reservations of the telescope, no task is started that would run into one. A running
    task is not aborted. If cameras will be unplugged for a reservation, the mastermind pauses at the start of the time
    to keep free. It stays paused, also after a restart, until start() is called after the reservation.
    """

    __module__ = "pyobs.modules.robotic"

    def __init__(
        self,
        schedule: ObservationArchive | dict[str, Any],
        runner: TaskRunner | dict[str, Any],
        tasks: TaskArchive | dict[str, Any] | None = None,
        allowed_late_start: int = 300,
        allowed_overrun: int | None = 300,
        after_task_sleep: int = 0,
        pause_on_local: str | list[str] | None = None,
        **kwargs: Any,
    ):
        """Initialize a new auto focus system.

        Args:
            schedule: Object that can return schedule.
            allowed_late_start: Allowed seconds to start late.
            allowed_overrun: Allowed time for a task to exceed its window in seconds, after which it is aborted.
                None disables the check.
            pause_on_local: Name(s) of modules, e.g. the telescope. If one of them goes to local mode, i.e. somebody
                on site takes control, the running task is aborted and no new one is started. The mastermind then stays
                paused, also after a restart and after the module has left local mode, until start() is called.
        """
        Module.__init__(self, **kwargs)

        # store
        self._allowed_late_start = allowed_late_start
        self._allowed_overrun = allowed_overrun
        self._running = False
        self._after_task_sleep = after_task_sleep
        self._pause_on_local = [pause_on_local] if isinstance(pause_on_local, str) else list(pause_on_local or [])
        self._paused = False
        self._abort_task = asyncio.Event()
        self._cant_run_reason: str | None = None
        self._next_observation: Observation | None = None
        self._project_priority: float | None = None
        self._observation: Observation | None = None

        # whether the weather turned bad since the current task was started
        self._bad_weather = False

        # add thread func
        self.add_background_task(self._run_thread, True)

        # get schedule and runner
        self._task_archive = self.add_child_object(tasks, TaskArchive) if tasks is not None else None
        self._observation_archive = self.add_child_object(schedule, ObservationArchive)
        self._task_runner = self.add_child_object(runner, TaskRunner, observation_archive=self._observation_archive)

        # observation name and exposure number
        self._task: Task | None = None
        self._task_target: Target | None = None
        self._obsnum: str | None = None
        self._task_start: Time | None = None
        self._task_eta: Time | None = None

        # per-night observation counter
        self._obsnum_cache = f"/pyobs/modules/{self.name}/obsnum.yaml"

        # remembers a pause because of local mode over a restart
        self._paused_cache = f"/pyobs/modules/{self.name}/paused.yaml"
        self._paused_lock = asyncio.Lock()

    async def _next_obsnum(self) -> str:
        """Compute and persist the next per-night observation number.

        Returns:
            Compound "<night>-<counter>" string, e.g. "20260810-001".
        """
        night = Time.now().night_obs(self._observer) if self._observer is not None else Time.now().datetime.date()
        night_str = night.strftime("%Y%m%d")

        # load cache, bump counter, reset on night change
        counter = 1
        try:
            cache = await self.vfs.read_yaml(self._obsnum_cache)
            if cache is not None and cache.get("night") == night_str:
                counter = cache["obsnum"] + 1
        except (FileNotFoundError, ValueError, IndexError):
            # IndexError: some VFS backends (e.g. MemoryFile) raise this for a missing file
            # instead of FileNotFoundError
            pass

        # write it back
        try:
            await self.vfs.write_yaml(self._obsnum_cache, {"night": night_str, "obsnum": counter})
        except (FileNotFoundError, ValueError):
            log.warning("Could not write obsnum cache file.")

        return f"{night_str}-{counter:03d}"

    def _estimate_duration(self, task: Task, time: Time) -> float:
        """Estimated duration of task in seconds, the same way the scheduler plans it.

        Using the raw ``task.duration`` here instead made the ETA (and thus the observation's end
        in the schedule) disagree with the scheduler's plan, so the schedule showed overlaps and
        reschedules after a task started planned around the wrong end.

        Args:
            task: Task to estimate.
            time: Time the task starts.

        Returns:
            Estimated duration in seconds, ``task.duration`` if the estimate fails.
        """
        capabilities = self._task_archive.get_instrument_capabilities() if self._task_archive is not None else None
        try:
            return task.estimate_duration(time=time, instrument_capabilities=capabilities)
        except Exception:
            log.exception("Could not estimate duration of task %s, using its duration instead.", task.name)
            return task.duration

    async def open(self) -> None:
        """Open module."""
        await Module.open(self)

        # subscribe to events
        if self._comm:
            await self.comm.register_event(TaskStartedEvent)
            await self.comm.register_event(TaskFailedEvent)
            await self.comm.register_event(TaskFinishedEvent)
            await self.comm.register_event(TaskSkippedEvent)
            await self.comm.register_event(BadWeatherEvent, self._on_bad_weather)

        # start, unless paused by local mode or a reservation before the restart
        self._running = True
        has_reservations = self._task_archive is not None and self._task_archive.has_reservations
        if (self._pause_on_local or has_reservations) and await self._load_paused():
            log.warning("Still paused since before the restart, waiting for start().")
            self._set_paused("Paused because of local mode or a reservation, waiting for start().")
        for module in self._pause_on_local:
            await self.comm.subscribe_presence(module, partial(self._on_presence, module))
        await self.comm.set_state(IRunning, RunningState(running=self._running))
        await self._publish_robotic_state()

    async def _load_paused(self) -> bool:
        """Whether the mastermind was paused by local mode or a reservation before the restart. If the file
        cannot be read for another reason than that it does not exist, it counts as paused: somebody might be at the
        telescope."""
        try:
            cache = await self.vfs.read_yaml(self._paused_cache)
            return bool(cache.get("paused", False)) if cache is not None else False
        except (FileNotFoundError, IndexError):
            # IndexError: see _next_obsnum()
            return False
        except Exception:
            log.exception("Could not read %s, staying paused.", self._paused_cache)
            return True

    async def _save_paused(self) -> None:
        """Store the current pause for the next start. Never raises."""
        # one at a time and always the current value, so that the last change wins
        async with self._paused_lock:
            try:
                await self.vfs.write_yaml(self._paused_cache, {"paused": self._paused})
            except Exception:
                log.exception("Could not write %s, a restart would not remember the pause.", self._paused_cache)

    def _set_paused(self, reason: str) -> None:
        """Start no new task and abort the running one."""
        self._paused = True
        self._running = False
        self._next_observation = None
        self._cant_run_reason = reason
        self._abort_task.set()

    async def _on_bad_weather(self, event: Event, sender: str) -> bool:
        """Remember that the weather turned bad, as the reason if the current task fails. It is not aborted here: the
        modules stop on their own, which usually ends it with an error that doesn't mention the weather."""
        self._bad_weather = True
        return True

    def _on_presence(self, module: str, state: ModuleState, error_string: str) -> None:
        """Pause if one of the watched modules goes to local mode."""
        if state != ModuleState.LOCAL or self._paused:
            return
        log.warning("Module %s is in local mode, pausing until start() is called.", module)
        self._set_paused(f"Paused because {module} was set to local mode, waiting for start().")
        self._pause_task = asyncio.create_task(self._announce_pause())

    def _current_unplugged_reservation(self) -> Reservation | None:
        """Reservation for which cameras are unplugged and that blocks the telescope right now."""
        reservations = self._task_archive.get_reservations() if self._task_archive is not None else None
        now = Time.now()
        return next((r for r in reservations or [] if r.cameras_unplugged and r.is_blocked(now)), None)

    async def _pause_for_reservation(self) -> None:
        """Pause if cameras will be unplugged, since somebody has to confirm that they are connected again."""
        if self._paused or self._current_unplugged_reservation() is None:
            return
        log.warning("Cameras will be unplugged for a reservation, pausing until start() is called after it.")
        self._set_paused("Paused because cameras are unplugged for a reservation, waiting for start().")
        await self._announce_pause()

    def _reservation_conflict(self, task: Task, now: Time) -> str | None:
        """Reason why the task must not start now because of a reservation, None if there is none."""
        if self._task_archive is None:
            return None
        reservations = self._task_archive.get_reservations()
        if reservations is None:
            return "Reservations of the telescope are not known yet."
        if not reservations:
            return None
        end = now + max(self._estimate_duration(task, now) - _RESERVATION_TOLERANCE, 0.0) * u.second
        for r in reservations:
            if r.is_blocked(now) or r.overlaps(now, end):
                return f"Telescope is reserved from {r.blocked_start.isot[:16]} to {r.blocked_end.isot[:16]} UTC."
        return None

    async def _announce_pause(self) -> None:
        """Store and publish the pause."""
        await self._save_paused()
        await self.comm.set_state(IRunning, RunningState(running=self._running))
        await self._publish_robotic_state()

    async def before_close(self) -> None:
        """Mark a running observation as aborted. Closing the module closes the archive, and the run loop is only
        cancelled after that, so it could no longer write anything. Also called by a MultiModule before it closes
        shared objects, which may include the archive."""
        await self._abort_current_observation()

    async def _abort_current_observation(self) -> None:
        """Mark the running observation as aborted in the archive and tell the scheduler. Never raises and is
        limited to _ABORT_TIMEOUT seconds, so that an unreachable portal cannot hang the shutdown."""
        observation = self._observation
        task = self._task
        if observation is None or task is None or observation.state != ObservationState.IN_PROGRESS:
            return

        log.warning("Module is closing, aborting task %s...", task.name)
        observation.end = Time.now()
        observation.state = ObservationState.ABORTED
        observation.failure_reason = STOPPED
        try:
            async with asyncio.timeout(_ABORT_TIMEOUT):
                await self._observation_archive.update_observation(observation)
        except Exception:
            log.exception("Could not mark task %s as aborted.", task.name)
        try:
            async with asyncio.timeout(_ABORT_TIMEOUT):
                await self.comm.send_event(TaskFailedEvent(name=task.name, id=task.id, obsnum=self._obsnum))
                await self._clear_current_task()
        except Exception:
            log.exception("Could not announce the abort of task %s.", task.name)

    async def _abort_stale_observations(self) -> None:
        """Mark observations that are still in progress as aborted. Only one task runs at a time and none has been
        started yet, so they are left over from a crashed or killed process. Never raises."""
        seen: set[Any] = set()
        try:
            for _ in range(_MAX_STALE_SWEEP):
                observation = await self._observation_archive.get_current_observation(self._task_archive)
                if observation is None or observation.state != ObservationState.IN_PROGRESS or observation.id in seen:
                    return
                seen.add(observation.id)
                log.warning("Found observation %s still in progress at startup, marking it as aborted.", observation.id)
                now = Time.now()
                if observation.end > now:
                    observation.end = now
                observation.state = ObservationState.ABORTED
                observation.failure_reason = STOPPED
                await self._observation_archive.update_observation(observation)
        except Exception:
            log.exception("Could not abort stale observations.")

    async def start(self, **kwargs: Any) -> None:
        """Starts a service. Also ends a pause because of local mode, see pause_on_local, or a reservation.

        Raises:
            ModuleLocalError: If one of the modules in pause_on_local is still in local mode.
            GeneralError: If cameras are unplugged for a reservation that has not ended yet.
        """
        for module in self._pause_on_local:
            client_state = self.comm.get_client_state(module)
            if client_state is not None and client_state[0] == ModuleState.LOCAL:
                raise exc.ModuleLocalError(f"Cannot start, module {module} is in local mode.")

        reservation = self._current_unplugged_reservation()
        if reservation is not None:
            raise exc.GeneralError(
                f"Cannot start, cameras are unplugged for a reservation until {reservation.blocked_end.isot[:16]} UTC. "
                "If it is over, change its end first."
            )

        log.info("Starting robotic system...")
        if self._paused:
            self._paused = False
            self._cant_run_reason = None
            self._abort_task.clear()
            await self._save_paused()
            if self._paused:
                # went to local mode again in the meantime
                raise exc.ModuleLocalError("Cannot start, went to local mode again.")
        self._running = True
        await self.comm.set_state(IRunning, RunningState(running=self._running))
        await self._publish_robotic_state()

    async def stop(self, **kwargs: Any) -> None:
        """Stops a service."""
        log.info("Stopping robotic system...")
        self._running = False
        await self.comm.set_state(IRunning, RunningState(running=self._running))
        await self._publish_robotic_state()

    async def _clear_current_task(self) -> None:
        """Forget the current task and publish the state."""
        self._task = None
        self._project_priority = None
        self._observation = None
        self._task_target = None
        self._obsnum = None
        self._task_start = None
        self._task_eta = None
        await self._publish_robotic_state()

    async def _publish_robotic_state(self) -> None:
        """Publish IRobotic state: current task (from self._task/...), and self._next_observation
        / self._cant_run_reason as last updated by _run_thread."""
        current = None
        if self._task is not None:
            current = RoboticTask(
                id=self._task.id,
                name=self._task.name,
                target=self._task_target.name if self._task_target is not None else None,
                start=self._task_start,
                end=self._task_eta,
                obsnum=self._obsnum,
                state=ObservationState.IN_PROGRESS.value,
                priority=self._task.priority,
            )
        next_task = RoboticTask.from_observation(self._next_observation) if self._next_observation else None
        await self.comm.set_state(
            IRobotic, RoboticState(current=current, next=next_task, cant_run_reason=self._cant_run_reason)
        )

    @staticmethod
    def _same_observation(a: Observation | None, b: Observation) -> bool:
        """Whether two observations refer to the same scheduled run.

        Delegates to `Observation.__eq__` (task id + window). `None` never matches.
        """
        return a is not None and a == b

    async def _track_next_observation(self, observation: Observation, reason: str | None) -> bool:
        """Update self._next_observation/_cant_run_reason and publish, but only if either
        actually changed since the last publish -- avoids spamming a state update every loop
        iteration while stuck on the same block (cannot-run, or late-start skip).

        Returns:
            Whether anything had changed (and was therefore published).
        """
        changed = reason != self._cant_run_reason or not self._same_observation(self._next_observation, observation)
        if changed:
            self._cant_run_reason = reason
            self._next_observation = observation
            await self._publish_robotic_state()
        return changed

    async def _run_thread(self) -> None:
        # wait a little
        await asyncio.sleep(5)

        # observations left in progress by a crashed or killed process
        await self._abort_stale_observations()

        # last observation skipped for starting too late; gates the warning + reschedule request
        # below so they fire once per distinct stale window, not once per 10s poll
        late_skipped: Observation | None = None

        # same for the last one skipped because of a reservation
        reserved_skipped: Observation | None = None

        # run until closed
        while True:
            # cameras unplugged for a reservation?
            await self._pause_for_reservation()

            # not running?
            if not self._running:
                # sleep a little and continue
                await asyncio.sleep(1)
                continue

            # get now
            now = Time.now()

            # find task that we want to run now
            observation: Observation | None = await self._observation_archive.get_next_observation(
                now, self._task_archive
            )
            if observation is None:
                # nothing scheduled at all -- publish once when this changes, not every loop
                if self._next_observation is not None or self._cant_run_reason is not None:
                    self._next_observation = None
                    self._cant_run_reason = None
                    await self._publish_robotic_state()
                await asyncio.sleep(10)
                continue

            if not await self._task_runner.can_run(observation.task, observation.target):
                reason = self._task_runner.cant_run_reason(observation.task)
                if await self._track_next_observation(observation, reason) and reason is not None:
                    log.info("Task %s cannot run: %s", observation.task.name, reason)
                await asyncio.sleep(10)
                continue

            # would it run into a reservation? The scheduler plans around them, but one can be too new for that
            reason = self._reservation_conflict(observation.task, now)
            if reason is not None:
                await self._track_next_observation(observation, reason)
                if not self._same_observation(reserved_skipped, observation):
                    log.warning("Not starting task %s: %s", observation.task.name, reason)
                    await self.comm.send_event(
                        TaskSkippedEvent(name=observation.task.name, id=observation.task.id, reason=reason)
                    )
                    reserved_skipped = observation
                await asyncio.sleep(10)
                continue

            # paused while looking for a task?
            if self._paused:
                continue

            # task can run — clear stored reason
            self._cant_run_reason = None
            self._next_observation = None

            # starting too late?
            if not observation.task.can_start_late:
                late_start = now - observation.start
                if late_start > self._allowed_late_start * u.second:
                    # keep the skipped observation visible as `next` rather than leaving
                    # whatever was last published stale for as long as this repeats -- published
                    # before the event send below so a concurrent state publish (e.g. a racing
                    # start()/stop() RPC) never observes the transient cleared-out state
                    await self._track_next_observation(observation, None)

                    # warn and ask for a reschedule, once per distinct stale window -- the
                    # scheduler's handler recomputes around a task it can no longer run on time
                    if not self._same_observation(late_skipped, observation):
                        log.warning(
                            "Time since start of window (%.1f) too long (>%.1f), skipping task...",
                            late_start.to_value("second"),
                            self._allowed_late_start,
                        )
                        await self.comm.send_event(
                            TaskSkippedEvent(
                                name=observation.task.name,
                                id=observation.task.id,
                                reason=f"start window missed by {late_start.to_value('second'):.0f}s",
                            )
                        )
                        late_skipped = observation

                    # sleep a little and skip
                    await asyncio.sleep(10)
                    continue

            # task is definitely not None here
            self._task = observation.task
            self._observation = observation
            self._task_target = observation.target
            self._project_priority = await self._lookup_project_priority(observation.task)
            self._obsnum = await self._next_obsnum()

            # ETA
            now = Time.now()
            eta = now + self._estimate_duration(self._task, now) * u.second
            window_end = observation.end  # scheduled end, observation.end is overwritten below
            self._task_start = now
            self._task_eta = eta

            # send event and change state
            await self.comm.send_event(
                TaskStartedEvent(name=self._task.name, id=self._task.id, eta=eta, obsnum=self._obsnum)
            )
            observation.state = ObservationState.IN_PROGRESS
            observation.start = now
            observation.end = eta
            observation.obsnum = self._obsnum
            observation.failure_reason = None
            self._bad_weather = False
            await self._observation_archive.update_observation(observation)
            await self._publish_robotic_state()

            # run task, abort if it exceeds its window by more than allowed_overrun
            log.info("Running task %s...", self._task.name)
            deadline: float | None = None
            if self._allowed_overrun is not None:
                deadline = (window_end + self._allowed_overrun * u.second - Time.now()).to_value("second")
            try:
                async with asyncio.timeout(deadline) as timeout:
                    await self._run_task(self._task, self._task_target)
            except Exception as e:
                if isinstance(e, TimeoutError) and timeout.expired():
                    log.warning(
                        "Task %s exceeded its window by more than %d s, aborted.",
                        self._task.name,
                        self._allowed_overrun,
                    )
                    state = ObservationState.ABORTED
                    reason = TOO_LONG
                elif isinstance(e, exc.ModuleLocalError):
                    log.warning("Task %s aborted: %s", self._task.name, e)
                    state = ObservationState.ABORTED
                    reason = LOCAL_MODE
                # a PyobsError is an expected/domain failure (e.g. acquisition out of tolerance) --
                # quiet INFO line, no traceback. Anything else is unexpected and needs a full
                # traceback to debug. e.log() also skips re-logging if some deeper layer (e.g. the
                # module's own execute()) already logged this same exception.
                else:
                    if isinstance(e, exc.PyobsError):
                        e.log(log, "INFO", f"Task {self._task.name} failed: {e}")
                    else:
                        log.exception("Task %s failed.", self._task.name)
                    state = ObservationState.FAILED
                    reason = failure_reason(e)
                # what the modules report after a shutdown because of the weather doesn't say so, e.g. an aborted
                # exposure, but somebody taking control is a reason of its own
                if self._bad_weather and reason != LOCAL_MODE:
                    reason = BAD_WEATHER
                observation.end = Time.now()
                observation.state = state
                observation.failure_reason = reason
                await self._observation_archive.update_observation(observation)
                await self.comm.send_event(TaskFailedEvent(name=self._task.name, id=self._task.id, obsnum=self._obsnum))
                await self._clear_current_task()
                continue

            # send event and change state
            await self.comm.send_event(TaskFinishedEvent(name=self._task.name, id=self._task.id, obsnum=self._obsnum))
            observation.end = Time.now()
            observation.state = ObservationState.COMPLETED
            await self._observation_archive.update_observation(observation)

            # finish
            log.info("Finished task %s.", self._task.name)
            await self._clear_current_task()

            # sleep?
            await asyncio.sleep(self._after_task_sleep)

    async def _run_task(self, task: Task, target: Target | None) -> None:
        """Run a task, but abort it if a module in pause_on_local goes to local mode.

        Raises:
            ModuleLocalError: If the task was aborted.
        """
        if not self._pause_on_local:
            await self._task_runner.run_task(task, target)
            return

        aborted = exc.ModuleLocalError("telescope was set to local mode.")
        if self._abort_task.is_set():
            raise aborted
        await run_abortable(
            self._task_runner.run_task(task, target), self._abort_task, None, aborted=aborted, timed_out=aborted
        )

    async def _lookup_project_priority(self, task: Task) -> float | None:
        """Priority of the project of the given task, or None if it cannot be determined (no task archive, an
        archive without projects, unknown project, project without priority). Looked up once when a task starts,
        so that all frames of a run carry the same value."""
        if self._task_archive is None or not task.project:
            return None
        try:
            projects = await self._task_archive.get_projects()
        except NotImplementedError:
            return None
        return next((p.priority for p in projects if p.code == task.project), None)

    async def get_fits_header_before(
        self, namespaces: list[str] | None = None, **kwargs: Any
    ) -> dict[str, FitsHeaderEntry]:
        """Returns FITS header for the current status of this module.

        Args:
            namespaces: If given, only return FITS headers for the given namespaces.

        Returns:
            Dictionary containing FITS headers.
        """

        # inside an observation?
        if self._task is not None:
            hdr = self._task.get_fits_headers()
            hdr["TASK"] = FitsHeaderEntry(self._task.name, "Name of task")
            hdr["REQNUM"] = FitsHeaderEntry(str(self._task.id), "Unique ID of task")
            if self._task.project:
                hdr["PROJECT"] = FitsHeaderEntry(self._task.project, "Project code")
            if self._obsnum is not None:
                hdr["OBSNUM"] = FitsHeaderEntry(self._obsnum, "Observation number (night-obsnum)")

            # what the frame was asked for: priorities and constraints of the task as it was when the run started
            if self._task.priority is not None:
                hdr["HIERARCH REQ PRIORITY"] = FitsHeaderEntry(float(self._task.priority), "")
            if self._project_priority is not None:
                hdr["HIERARCH REQ PROJECT PRIORITY"] = FitsHeaderEntry(float(self._project_priority), "")
            if self._observation is not None and self._observation.priority is not None:
                # the value the scheduler ranked this slot by when it planned it (merit times task priority times
                # project priority), only set by schedulers that fill Observation.priority
                hdr["HIERARCH REQ MERIT"] = FitsHeaderEntry(float(self._observation.priority), "plan-time rank")
            counts: dict[type, int] = {}
            for constraint in self._task.constraints:
                counts[type(constraint)] = counts.get(type(constraint), 0) + 1
                for key, entry in constraint.get_fits_headers(counts[type(constraint)]).items():
                    if key in hdr:
                        log.debug("Header %s already set, ignoring the one of %s.", key, type(constraint).__name__)
                        continue
                    hdr[key] = entry
            hdr.update(version_fits_headers(self.name))
            return hdr
        else:
            return {}


__all__ = ["Mastermind"]
