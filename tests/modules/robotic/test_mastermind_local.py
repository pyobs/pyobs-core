"""Tests for Mastermind's pause_on_local: local mode of the telescope aborts the task and pauses until start()."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import astropy.units as u
import pytest

from pyobs.comm import Comm
from pyobs.events import TaskFailedEvent, TaskStartedEvent
from pyobs.modules.robotic.mastermind import Mastermind
from pyobs.robotic import Observation, ObservationArchive, ObservationState
from pyobs.robotic.task import Task
from pyobs.robotic.taskrunner import TaskRunner
from pyobs.utils import exceptions as exc
from pyobs.utils.enums import ModuleState
from pyobs.utils.time import Time


class _Setup:
    """A mastermind with a fake telescope presence and a VFS that only holds one dict per file."""

    def __init__(self, files: dict[str, Any] | None = None, **kwargs: Any):
        self.files = {} if files is None else files
        self.state = ModuleState.READY
        self.callbacks: list[Callable[[ModuleState, str], None]] = []

        comm = MagicMock(spec=Comm)
        comm.name = "robotic"
        comm.get_client_state.side_effect = lambda module: (self.state, "")

        async def subscribe(module: str, callback: Callable[[ModuleState, str], None]) -> None:
            assert module == "telescope"
            self.callbacks.append(callback)
            callback(self.state, "")

        comm.subscribe_presence.side_effect = subscribe
        self.mm = Mastermind(
            comm=comm,
            schedule=MagicMock(spec=ObservationArchive),
            runner=MagicMock(spec=TaskRunner),
            **{"pause_on_local": "telescope", **kwargs},
        )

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

    async def set_state(self, state: ModuleState) -> None:
        self.state = state
        for callback in self.callbacks:
            callback(state, "")
        for _ in range(10):
            await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_local_pauses_and_only_start_ends_it() -> None:
    s = _Setup()
    await s.open()
    assert s.mm._running is True

    await s.set_state(ModuleState.LOCAL)
    assert s.mm._running is False
    assert "telescope" in (s.mm._cant_run_reason or "")
    with pytest.raises(exc.ModuleLocalError):
        await s.mm.start()
    assert s.mm._running is False

    await s.set_state(ModuleState.READY)
    assert s.mm._running is False

    await s.mm.start()
    assert s.mm._running is True
    assert s.mm._cant_run_reason is None


@pytest.mark.asyncio
async def test_pause_survives_a_restart() -> None:
    first = _Setup()
    await first.open()
    await first.set_state(ModuleState.LOCAL)

    second = _Setup(files=first.files)  # telescope is ready again
    await second.open()
    assert second.mm._running is False

    await second.mm.start()
    third = _Setup(files=second.files)
    await third.open()
    assert third.mm._running is True


@pytest.mark.asyncio
async def test_local_at_startup_pauses() -> None:
    s = _Setup()
    s.state = ModuleState.LOCAL
    await s.open()
    assert s.mm._running is False


@pytest.mark.asyncio
async def test_unreadable_pause_file_counts_as_paused() -> None:
    s = _Setup()
    s.mm._vfs.read_yaml = AsyncMock(side_effect=PermissionError("no"))
    await s.open()
    assert s.mm._running is False


@pytest.mark.asyncio
async def test_without_option_nothing_changes() -> None:
    s = _Setup(pause_on_local=None)
    await s.open()
    assert s.mm._running is True
    assert not s.callbacks


@pytest.mark.asyncio
async def test_local_aborts_the_running_task_and_starts_no_other(mocker) -> None:
    s = _Setup()
    await s.open()
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def run_task(*args: Any) -> None:
        started.set()
        try:
            await asyncio.sleep(3600)
        finally:
            cancelled.set()

    now = Time.now()
    observation = Observation(id=1, task=Task(id=1, name="task1", duration=600.0), start=now, end=now + 600 * u.second)
    s.mm._observation_archive.get_current_observation = AsyncMock(return_value=None)
    s.mm._observation_archive.get_next_observation = AsyncMock(return_value=observation)
    s.mm._observation_archive.update_observation = AsyncMock()
    s.mm._task_runner.can_run = AsyncMock(return_value=True)
    s.mm._task_runner.run_task = AsyncMock(side_effect=run_task)

    real_sleep = asyncio.sleep

    async def fake_sleep(t: float) -> None:
        await real_sleep(t if t > 100 else 0.001)

    mocker.patch("pyobs.modules.robotic.mastermind.asyncio.sleep", side_effect=fake_sleep)
    loop = asyncio.create_task(s.mm._run_thread())
    try:
        await asyncio.wait_for(started.wait(), 5)
        await s.set_state(ModuleState.LOCAL)
        await asyncio.wait_for(cancelled.wait(), 5)
        await real_sleep(0.05)
    finally:
        loop.cancel()

    assert observation.state == ObservationState.ABORTED
    assert s.mm._task_runner.run_task.await_count == 1
    events = [type(c.args[0]) for c in s.mm._comm.send_event.await_args_list]
    assert events == [TaskStartedEvent, TaskFailedEvent]
    assert "telescope" in (s.mm._cant_run_reason or "")
