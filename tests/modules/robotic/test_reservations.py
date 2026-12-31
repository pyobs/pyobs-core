"""Scheduler and mastermind with reservations of the telescope."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import astropy.units as u
import pytest

from pyobs.comm import Comm
from pyobs.events import TaskSkippedEvent
from pyobs.modules.robotic.mastermind import Mastermind
from pyobs.modules.robotic.scheduler import Scheduler
from pyobs.robotic import (
    Observation,
    ObservationArchive,
    ObservationState,
    Reservation,
    Task,
    TaskArchive,
)
from pyobs.robotic.scheduler import TaskScheduler
from pyobs.robotic.taskrunner import TaskRunner
from pyobs.utils import exceptions as exc
from pyobs.utils.time import Time

# before it gets patched
_real_sleep = asyncio.sleep


def at(minutes: float) -> Time:
    return Time.now() + minutes * u.minute


def reservation(start: float, end: float, unplugged: bool = False, warmup: float = 0) -> Reservation:
    return Reservation(
        id=1,
        start=at(start),
        end=at(end),
        blocked_start=at(start - warmup),
        blocked_end=at(end),
        cameras_unplugged=unplugged,
    )


def make_archive(reservations: list[Reservation] | None) -> Any:
    archive = AsyncMock(spec=TaskArchive)
    archive.has_reservations = True
    archive.get_reservations = MagicMock(return_value=reservations)
    archive.get_instrument_capabilities = MagicMock(return_value=None)
    archive.get_projects.return_value = []
    archive.get_schedulable_tasks.return_value = []
    return archive


async def run_briefly(mocker: Any, module: str, coro: Any, iterations: int = 6) -> None:
    count = 0

    async def fake_sleep(t: float) -> None:
        nonlocal count
        count += 1
        if count >= iterations:
            raise asyncio.CancelledError()
        await _real_sleep(0)

    mocker.patch(f"pyobs.modules.robotic.{module}.asyncio.sleep", side_effect=fake_sleep)
    with pytest.raises(asyncio.CancelledError):
        await coro


# ── Mastermind ───────────────────────────────────────────────────────────────


class Setup:
    def __init__(self, reservations: list[Reservation] | None, files: dict[str, Any] | None = None):
        self.files = {} if files is None else files
        self.archive = make_archive(reservations)
        comm: Any = MagicMock(spec=Comm)
        comm.name = "robotic"
        self.runner: Any = MagicMock(spec=TaskRunner)
        self.runner.can_run = AsyncMock(return_value=True)
        self.runner.run_task = AsyncMock()
        schedule: Any = AsyncMock(spec=ObservationArchive)
        schedule.get_current_observation.return_value = None
        task = Task(id=1, name="task", duration=1800)
        schedule.get_next_observation.side_effect = lambda *args: Observation(
            id=1, task=task, start=self.start, end=self.start + 30 * u.minute, state=ObservationState.PENDING
        )
        self.start = at(-0.1)
        self.mm = Mastermind(comm=comm, schedule=schedule, runner=self.runner, tasks=self.archive)
        self.comm = comm

        async def read_yaml(name: str) -> Any:
            if name not in self.files:
                raise FileNotFoundError(name)
            return self.files[name]

        async def write_yaml(name: str, data: Any) -> None:
            self.files[name] = data

        self.mm._vfs = MagicMock(read_yaml=read_yaml, write_yaml=write_yaml)

    async def open(self) -> None:
        self.mm._background_tasks = []
        await self.mm.open()

    async def run(self, mocker: Any) -> None:
        self.mm._running = not self.mm._paused
        await run_briefly(mocker, "mastermind", self.mm._run_thread())

    @property
    def started(self) -> bool:
        return bool(self.runner.run_task.await_count > 0)

    @property
    def skipped(self) -> list[Any]:
        events = [c.args[0] for c in self.comm.send_event.await_args_list]
        return [e for e in events if isinstance(e, TaskSkippedEvent)]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reservations, starts",
    [
        ([], True),
        (None, False),  # not known yet
        ([dict(start=60, end=120)], True),
        ([dict(start=20, end=120)], False),
        ([dict(start=60, end=120, unplugged=True, warmup=45)], False),
        ([dict(start=10, end=12)], False),  # within the task
        ([dict(start=-10, end=20)], False),
        ([dict(start=-60, end=-1, unplugged=True)], True),
        ([dict(start=29.8, end=60)], True),  # ends a few seconds late, since it started late
    ],
)
async def test_mastermind_starts_no_task_into_reservation(mocker: Any, reservations: Any, starts: bool) -> None:
    # created here, since parameters are created when pytest collects the tests, which can be minutes earlier
    s = Setup(None if reservations is None else [reservation(**r) for r in reservations])
    await s.run(mocker)
    assert s.started is starts
    assert s.mm._paused is False
    if not starts:
        assert len(s.skipped) == 1
        assert "eserv" in (s.mm._cant_run_reason or "")


@pytest.mark.asyncio
async def test_mastermind_pauses_for_unplugged_cameras_until_start(mocker: Any) -> None:
    s = Setup([reservation(30, 90, unplugged=True, warmup=45)])
    await s.open()
    await s.run(mocker)
    assert not s.started
    assert s.mm._paused is True and s.mm._running is False
    with pytest.raises(exc.GeneralError):
        await s.mm.start()

    # reservation is over, also after a restart
    second = Setup([], files=s.files)
    await second.open()
    assert second.mm._paused is True
    await second.run(mocker)
    assert not second.started

    await second.mm.start()
    assert second.mm._running is True and second.mm._paused is False
    await second.run(mocker)
    assert second.started


@pytest.mark.asyncio
async def test_mastermind_continues_by_itself_if_cameras_stay_connected(mocker: Any) -> None:
    s = Setup([reservation(-10, 20)])
    await s.open()
    await s.run(mocker)
    assert not s.started and s.mm._running is True

    s.archive.get_reservations.return_value = []
    await s.run(mocker)
    assert s.started


# ── Scheduler ────────────────────────────────────────────────────────────────


def make_scheduler(reservations: list[Reservation] | None) -> tuple[Scheduler, Any, Any]:
    calls: list[dict[str, Any]] = []

    async def schedule(*args: Any, **kwargs: Any) -> Any:
        calls.append(kwargs)
        for item in ():
            yield item

    task_scheduler: Any = MagicMock(spec=TaskScheduler)
    task_scheduler.schedule = schedule
    observations: Any = AsyncMock(spec=ObservationArchive)
    observations.get_current_observation.return_value = None
    archive = make_archive(reservations)
    module = Scheduler(scheduler=task_scheduler, tasks=archive, schedule=observations, comm=MagicMock(spec=Comm))
    return module, archive, calls


@pytest.mark.asyncio
async def test_scheduler_passes_blocked_times(mocker: Any) -> None:
    r = reservation(60, 120, unplugged=True, warmup=45)
    module, _, calls = make_scheduler([r])
    await module._update_schedule()
    await run_briefly(mocker, "scheduler", module._schedule_worker())
    assert len(calls) == 1
    assert calls[0]["blocked"] == [(r.blocked_start, r.blocked_end)]


@pytest.mark.asyncio
async def test_scheduler_without_reservations_gets_no_extra_parameter(mocker: Any) -> None:
    module, _, calls = make_scheduler([])
    module._need_update = module._initial_update_done = True
    await run_briefly(mocker, "scheduler", module._schedule_worker())
    assert len(calls) == 1
    assert "blocked" not in calls[0]


@pytest.mark.asyncio
async def test_scheduler_waits_for_reservations_and_keeps_the_schedule(mocker: Any) -> None:
    module, archive, calls = make_scheduler(None)
    await module._update_schedule()
    await run_briefly(mocker, "scheduler", module._schedule_worker())
    assert calls == []
    module._schedule.clear_schedule.assert_not_awaited()  # type: ignore[attr-defined]

    archive.get_reservations.return_value = []
    module._need_update = False
    await module._update_schedule()
    assert module._need_update is True


@pytest.mark.asyncio
async def test_scheduler_only_reacts_to_changed_times() -> None:
    r = reservation(60, 120)
    module, archive, _ = make_scheduler([r])
    await module._update_schedule()
    assert module._need_update is True

    async def changed(reservations: list[Reservation]) -> bool:
        module._need_update = False
        archive.get_reservations.return_value = reservations
        await module._update_schedule()
        return module._need_update

    assert not await changed([r.model_copy()])
    assert not await changed([r, reservation(-60, -10)])  # over
    assert await changed([r.model_copy(update={"blocked_start": at(30)})])
    assert await changed([])
