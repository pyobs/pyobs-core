from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import astropy.units as u
import pytest
from astroplan import Observer
from astropy.coordinates import EarthLocation
from astropy.utils import iers

from pyobs.comm import Comm
from pyobs.events import BadWeatherEvent, TaskFailedEvent, TaskFinishedEvent, TaskSkippedEvent, TaskStartedEvent
from pyobs.interfaces import FitsHeaderEntry
from pyobs.modules.robotic.mastermind import Mastermind
from pyobs.robotic import Observation, ObservationArchive, ObservationState, TaskArchive
from pyobs.robotic.failurereason import failure_reason
from pyobs.robotic.scheduler.constraints import (
    AirmassConstraint,
    MoonIlluminationConstraint,
    MoonSeparationConstraint,
    SolarElevationConstraint,
    TimeConstraint,
)
from pyobs.robotic.scheduler.constraints.constraint import Constraint
from pyobs.robotic.task import Project, Task
from pyobs.robotic.taskrunner import TaskRunner
from pyobs.utils import exceptions as exc
from pyobs.utils.time import Time
from pyobs.vfs import VirtualFileSystem


def make_mastermind(**kwargs) -> Mastermind:
    comm = MagicMock(spec=Comm)
    comm.name = "test-mastermind"
    schedule = MagicMock(spec=ObservationArchive)
    runner = MagicMock(spec=TaskRunner)
    return Mastermind(comm=comm, schedule=schedule, runner=runner, **kwargs)


@pytest.mark.asyncio
async def test_get_fits_header_before_no_task_returns_empty() -> None:
    mm = make_mastermind()
    assert await mm.get_fits_header_before() == {}


@pytest.mark.asyncio
async def test_get_fits_header_before_includes_version_headers(mocker) -> None:
    mocker.patch(
        "pyobs.modules.robotic.mastermind.version_fits_headers",
        return_value={"HIERARCH TESTMASTERMIND VERSION PYOBS-CORE": FitsHeaderEntry("2.4.1", "")},
    )
    mm = make_mastermind()
    mm._task = Task(id=1, name="task1")

    hdr = await mm.get_fits_header_before()

    assert hdr["HIERARCH TESTMASTERMIND VERSION PYOBS-CORE"].value == "2.4.1"


# ── REQ cards: what the frame was asked for (#962) ───────────────────────────


def make_request_task(**kwargs) -> Task:
    return Task(id=1, name="task1", project="p1", **kwargs)


@pytest.mark.asyncio
async def test_header_has_priority_and_all_constraint_cards(mocker) -> None:
    mocker.patch("pyobs.modules.robotic.mastermind.version_fits_headers", return_value={})
    mm = make_mastermind()
    start = Time("2026-10-13T20:00:00")
    mm._task = make_request_task(
        priority=2.5,
        constraints=[
            AirmassConstraint(max_airmass=1.4),
            MoonSeparationConstraint(min_distance=20.0),
            MoonIlluminationConstraint(max_phase=0.5),
            SolarElevationConstraint(),
            TimeConstraint(start=start, end=start + 1.0 * u.hour),
        ],
    )
    mm._project_priority = 3.0

    hdr = await mm.get_fits_header_before()

    assert {k: v.value for k, v in hdr.items() if k.startswith("HIERARCH REQ")} == {
        "HIERARCH REQ PRIORITY": 2.5,
        "HIERARCH REQ PROJECT PRIORITY": 3.0,
        "HIERARCH REQ AIRMASS MAX": 1.4,
        "HIERARCH REQ MOONDIST MIN": 20.0,
        "HIERARCH REQ MOONFRAC MAX": 0.5,
        "HIERARCH REQ SUNALT MAX": -18.0,
        "HIERARCH REQ TIME START": "2026-10-13T20:00:00.000",
        "HIERARCH REQ TIME END": "2026-10-13T21:00:00.000",
    }
    assert hdr["REQNUM"].value == "1"


@pytest.mark.asyncio
async def test_header_numbers_constraints_of_the_same_type(mocker) -> None:
    mocker.patch("pyobs.modules.robotic.mastermind.version_fits_headers", return_value={})
    mm = make_mastermind()
    start = Time("2026-10-13T20:00:00")
    mm._task = make_request_task(
        constraints=[
            SolarElevationConstraint(max_elevation=-12.0),
            SolarElevationConstraint(max_elevation=-18.0),
            TimeConstraint(start=start, end=start + 1.0 * u.hour),
            TimeConstraint(start=start + 2.0 * u.hour, end=start + 3.0 * u.hour),
        ]
    )

    hdr = await mm.get_fits_header_before()

    assert hdr["HIERARCH REQ SUNALT MAX"].value == -12.0
    assert hdr["HIERARCH REQ SUNALT2 MAX"].value == -18.0
    assert hdr["HIERARCH REQ TIME START"].value == "2026-10-13T20:00:00.000"
    assert hdr["HIERARCH REQ TIME2 START"].value == "2026-10-13T22:00:00.000"


@pytest.mark.asyncio
async def test_header_without_constraints_and_priority_has_no_req_cards(mocker) -> None:
    mocker.patch("pyobs.modules.robotic.mastermind.version_fits_headers", return_value={})
    mm = make_mastermind()
    mm._task = make_request_task(priority=None)

    hdr = await mm.get_fits_header_before()

    assert not [k for k in hdr if k.startswith("HIERARCH REQ")]
    assert hdr["TASK"].value == "task1"


@pytest.mark.asyncio
async def test_header_plugin_constraint_adds_nothing(mocker) -> None:
    class PluginConstraint(Constraint):
        def to_astroplan(self):
            raise NotImplementedError

        async def __call__(self, time, task, data) -> bool:
            return True

    mocker.patch("pyobs.modules.robotic.mastermind.version_fits_headers", return_value={})
    mm = make_mastermind()
    mm._task = make_request_task(priority=None, constraints=[PluginConstraint()])

    hdr = await mm.get_fits_header_before()

    assert not [k for k in hdr if k.startswith("HIERARCH REQ")]


@pytest.mark.asyncio
async def test_header_keeps_first_card_on_a_key_clash(mocker) -> None:
    class StrictAirmass(AirmassConstraint):
        pass

    mocker.patch("pyobs.modules.robotic.mastermind.version_fits_headers", return_value={})
    mm = make_mastermind()
    mm._task = make_request_task(
        priority=None, constraints=[AirmassConstraint(max_airmass=1.3), StrictAirmass(max_airmass=1.1)]
    )

    hdr = await mm.get_fits_header_before()

    assert hdr["HIERARCH REQ AIRMASS MAX"].value == 1.3


@pytest.mark.asyncio
async def test_header_has_the_plan_time_merit(mocker) -> None:
    mocker.patch("pyobs.modules.robotic.mastermind.version_fits_headers", return_value={})
    mm = make_mastermind()
    mm._task = make_request_task(priority=None)
    mm._observation = make_observation(mm._task)
    mm._observation.priority = 2.5

    hdr = await mm.get_fits_header_before()

    assert hdr["HIERARCH REQ MERIT"].value == 2.5


@pytest.mark.asyncio
async def test_header_without_merit_has_no_merit_card(mocker) -> None:
    mocker.patch("pyobs.modules.robotic.mastermind.version_fits_headers", return_value={})
    mm = make_mastermind()
    mm._task = make_request_task(priority=None)
    mm._observation = make_observation(mm._task)  # priority None, e.g. AstroplanScheduler or an LCO observation

    hdr = await mm.get_fits_header_before()

    assert "HIERARCH REQ MERIT" not in hdr


@pytest.mark.asyncio
async def test_observation_is_kept_during_the_run_and_cleared_afterwards(mocker) -> None:
    mm = make_mastermind()
    observation = make_observation(make_request_task(), start=Time.now())
    observation.priority = 7.0
    _prepare(mm, [observation])
    mm._next_obsnum = AsyncMock(return_value="20261013-001")
    seen: list[object] = []

    async def run_task(task: Task, target: object) -> None:
        seen.append(mm._observation)

    mm._task_runner.run_task = run_task

    await _run_briefly(mm, mocker, iterations=2)

    assert seen == [observation]
    assert mm._observation is None


@pytest.mark.asyncio
async def test_observation_is_cleared_after_a_failed_task(mocker) -> None:
    mm = make_mastermind()
    _prepare(mm, [make_observation(make_request_task(), start=Time.now())])
    mm._next_obsnum = AsyncMock(return_value="20261013-001")
    mm._task_runner.run_task = AsyncMock(side_effect=RuntimeError("failed"))
    mm._observation_archive.get_next_observation = AsyncMock(
        side_effect=[make_observation(make_request_task(), start=Time.now()), asyncio.CancelledError()]
    )

    await _run_briefly(mm, mocker)

    assert mm._observation is None


@pytest.mark.asyncio
async def test_lookup_project_priority() -> None:
    mm = make_mastermind()
    task = make_request_task()

    # no task archive
    mm._task_archive = None
    assert await mm._lookup_project_priority(task) is None

    # archive with the project
    mm._task_archive = MagicMock()
    mm._task_archive.get_projects = AsyncMock(return_value=[Project(code="x"), Project(code="p1", priority=4.0)])
    assert await mm._lookup_project_priority(task) == 4.0

    # unknown project, project without priority, task without project
    assert await mm._lookup_project_priority(Task(id=2, name="t", project="other")) is None
    mm._task_archive.get_projects = AsyncMock(return_value=[Project(code="p1", priority=None)])
    assert await mm._lookup_project_priority(task) is None
    assert await mm._lookup_project_priority(Task(id=3, name="t")) is None

    # archive without projects (e.g. filesystem)
    mm._task_archive.get_projects = AsyncMock(side_effect=NotImplementedError)
    assert await mm._lookup_project_priority(task) is None


@pytest.mark.asyncio
async def test_project_priority_is_taken_at_task_start_and_cleared_afterwards(mocker) -> None:
    mocker.patch("pyobs.modules.robotic.mastermind.version_fits_headers", return_value={})
    mm = make_mastermind()
    project = Project(code="p1", priority=4.0)
    mm._task_archive = MagicMock()
    mm._task_archive.get_projects = AsyncMock(return_value=[project])
    _prepare(mm, [make_observation(make_request_task(), start=Time.now())])
    mm._next_obsnum = AsyncMock(return_value="20261013-001")

    seen: list[object] = []

    async def run_task(task: Task, target: object) -> None:
        # the project changes while the task runs: the frames of this run keep the value from the start
        project.priority = 9.0
        hdr = await mm.get_fits_header_before()
        seen.append(hdr["HIERARCH REQ PROJECT PRIORITY"].value)

    mm._task_runner.run_task = run_task

    await _run_briefly(mm, mocker, iterations=2)  # cancelled in the sleep after the first task

    assert seen == [4.0]
    assert mm._project_priority is None


@pytest.mark.asyncio
async def test_project_priority_is_cleared_after_a_failed_task(mocker) -> None:
    mm = make_mastermind()
    mm._task_archive = MagicMock()
    mm._task_archive.get_projects = AsyncMock(return_value=[Project(code="p1", priority=4.0)])
    _prepare(mm, [make_observation(make_request_task(), start=Time.now())])
    mm._next_obsnum = AsyncMock(return_value="20261013-001")
    mm._task_runner.run_task = AsyncMock(side_effect=RuntimeError("failed"))
    # a failed task loops straight on without sleeping: end the loop with the second lookup
    mm._observation_archive.get_next_observation = AsyncMock(
        side_effect=[make_observation(make_request_task(), start=Time.now()), asyncio.CancelledError()]
    )

    await _run_briefly(mm, mocker)

    assert mm._project_priority is None
    assert mm._task is None


# ── _same_observation ────────────────────────────────────────────────────────


def make_observation(task: Task, start: Time | None = None, duration: float = 1800.0) -> Observation:
    if start is None:
        start = Time.now() - 10.0 * u.minute
    return Observation(task=task, start=start, end=start + duration * u.second, state=ObservationState.PENDING)


def test_same_observation_none_never_matches() -> None:
    assert Mastermind._same_observation(None, make_observation(Task(id=1, name="a"))) is False


def test_same_observation_matches_task_and_window() -> None:
    task = Task(id=1, name="a")
    start = Time("2026-09-10T22:00:00", scale="utc")
    a = make_observation(task, start)

    assert Mastermind._same_observation(a, make_observation(task, start)) is True
    assert Mastermind._same_observation(a, make_observation(task, start + 1 * u.second)) is False
    assert Mastermind._same_observation(a, make_observation(Task(id=2, name="a"), start)) is False


# ── TaskSkippedEvent emission ────────────────────────────────────────────────


class LateStartTask(Task):
    """Task that may start after its scheduled time."""

    @property
    def can_start_late(self) -> bool:
        return True


def _prepare(mm: Mastermind, observations: list[Observation]) -> None:
    """Wire up mocks so _run_thread can be driven through the late-start-skip branch."""
    mm._running = True
    mm._comm.set_state = AsyncMock()
    mm._comm.send_event = AsyncMock()
    mm._observation_archive.update_observation = AsyncMock()
    mm._observation_archive.get_current_observation = AsyncMock(return_value=None)
    mm._task_runner.can_run = AsyncMock(return_value=True)
    mm._task_runner.run_task = AsyncMock()

    calls = {"n": 0}

    def _next_observation(*args, **kwargs) -> Observation:
        i = min(calls["n"], len(observations) - 1)
        calls["n"] += 1
        return observations[i]

    mm._observation_archive.get_next_observation = AsyncMock(side_effect=_next_observation)


async def _run_briefly(mm: Mastermind, mocker, iterations: int = 8) -> None:
    """Run _run_thread with the initial 5s delay and inter-loop sleeps collapsed."""
    call_count = 0
    real_sleep = asyncio.sleep

    async def fake_sleep(t: float) -> None:
        nonlocal call_count
        call_count += 1
        if call_count >= iterations:
            raise asyncio.CancelledError()
        await real_sleep(0)

    mocker.patch("pyobs.modules.robotic.mastermind.asyncio.sleep", side_effect=fake_sleep)
    with pytest.raises(asyncio.CancelledError):
        await mm._run_thread()


def _skipped_events(mm: Mastermind) -> list[TaskSkippedEvent]:
    return [c.args[0] for c in mm._comm.send_event.await_args_list if isinstance(c.args[0], TaskSkippedEvent)]


@pytest.mark.asyncio
async def test_run_thread_sends_task_skipped_once_per_stale_window(mocker) -> None:
    mm = make_mastermind()
    _prepare(mm, [make_observation(Task(id=1, name="task1"), duration=1800.0)])

    await _run_briefly(mm, mocker, iterations=8)

    skipped = _skipped_events(mm)
    assert len(skipped) == 1
    assert skipped[0].name == "task1"
    assert skipped[0].id == 1
    assert "start window missed" in skipped[0].reason


@pytest.mark.asyncio
async def test_run_thread_sends_new_task_skipped_for_distinct_stale_window(mocker) -> None:
    mm = make_mastermind()
    _prepare(
        mm,
        [
            make_observation(Task(id=1, name="task1")),
            make_observation(Task(id=2, name="task2")),
        ],
    )

    await _run_briefly(mm, mocker, iterations=10)

    assert [e.id for e in _skipped_events(mm)] == [1, 2]


@pytest.mark.asyncio
async def test_run_thread_does_not_skip_when_task_may_start_late(mocker) -> None:
    mm = make_mastermind()
    mm._vfs = MagicMock()
    mm._vfs.read_yaml = AsyncMock(return_value=None)
    mm._vfs.write_yaml = AsyncMock()
    _prepare(mm, [make_observation(LateStartTask(id=1, name="flats", duration=60.0))])

    await _run_briefly(mm, mocker, iterations=6)

    assert _skipped_events(mm) == []


# ── allowed_overrun ──────────────────────────────────────────────────────────


def _overrun_mastermind(mocker, run_task, allowed_overrun: int | None) -> tuple[Mastermind, Observation]:
    mm = make_mastermind(allowed_overrun=allowed_overrun)
    mm._vfs = MagicMock()
    mm._vfs.read_yaml = AsyncMock(return_value=None)
    mm._vfs.write_yaml = AsyncMock()
    # window ended 10 s ago, so the deadline has passed (or not, depending on allowed_overrun)
    obs = make_observation(
        LateStartTask(id=1, name="flats", duration=60.0), start=Time.now() - 70.0 * u.second, duration=60.0
    )
    _prepare(mm, [obs])
    mm._task_runner.run_task = AsyncMock(side_effect=run_task)
    # hand out the observation once, then nothing, so a finished/failed task is not picked up again
    mm._observation_archive.get_next_observation = AsyncMock(side_effect=[obs, None, None, None, None, None, None])
    return mm, obs


def _sent(mm: Mastermind, cls: type) -> list:
    return [c.args[0] for c in mm._comm.send_event.await_args_list if isinstance(c.args[0], cls)]


@pytest.mark.asyncio
async def test_run_thread_aborts_task_exceeding_overrun(mocker) -> None:
    cancelled = False

    async def hang(*args, **kwargs) -> None:
        nonlocal cancelled
        try:
            await asyncio.Event().wait()  # not asyncio.sleep, which _run_briefly patches
        except asyncio.CancelledError:
            cancelled = True
            raise

    mm, obs = _overrun_mastermind(mocker, hang, allowed_overrun=0)
    await _run_briefly(mm, mocker, iterations=3)

    assert cancelled
    assert obs.state == ObservationState.ABORTED
    assert obs.failure_reason == "Took longer than planned"
    assert len(_sent(mm, TaskFailedEvent)) == 1
    assert _sent(mm, TaskFinishedEvent) == []
    assert mm._task is None


@pytest.mark.asyncio
async def test_run_thread_overrun_none_disables_abort(mocker) -> None:
    mm, obs = _overrun_mastermind(mocker, None, allowed_overrun=None)
    await _run_briefly(mm, mocker, iterations=3)

    assert obs.state == ObservationState.COMPLETED
    assert len(_sent(mm, TaskFinishedEvent)) >= 1


@pytest.mark.asyncio
async def test_run_thread_task_within_overrun_completes(mocker) -> None:
    mm, obs = _overrun_mastermind(mocker, None, allowed_overrun=300)
    await _run_briefly(mm, mocker, iterations=3)

    assert obs.state == ObservationState.COMPLETED


@pytest.mark.asyncio
async def test_run_thread_task_own_timeout_is_failed_not_aborted(mocker) -> None:
    async def own_timeout(*args, **kwargs) -> None:
        raise TimeoutError("rpc timed out")

    mm, obs = _overrun_mastermind(mocker, own_timeout, allowed_overrun=300)
    await _run_briefly(mm, mocker, iterations=3)

    assert obs.state == ObservationState.FAILED
    assert len(_sent(mm, TaskFailedEvent)) == 1


# ── failure reason ───────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "error, bad_weather, state, reason",
    [
        (exc.AcquisitionError("Could not acquire target."), False, "failed", "Target could not be acquired"),
        (exc.GrabImageError("Aborted exposure."), False, "failed", "Camera error"),
        (exc.GrabImageError("Aborted exposure."), True, "failed", "Bad weather"),
        (RuntimeError("http://10.0.0.1/secret"), False, "failed", "Internal error"),
        (TimeoutError("rpc timed out"), False, "failed", "Internal error"),
        (exc.ModuleLocalError("local"), True, "aborted", "Telescope or another device was set to local mode"),
    ],
)
@pytest.mark.asyncio
async def test_failure_reason_is_sent_with_the_state(mocker, error, bad_weather, state, reason) -> None:
    mm: Mastermind

    async def fail(*args, **kwargs) -> None:
        if bad_weather:
            await mm._on_bad_weather(BadWeatherEvent(), "weather")
        raise error

    mm, obs = _overrun_mastermind(mocker, fail, allowed_overrun=300)
    sent: list[tuple[str, str | None]] = []

    async def update(observation: Observation) -> None:
        data = observation.model_dump(mode="json")
        sent.append((data["state"], data["failure_reason"]))

    mm._observation_archive.update_observation = update
    await _run_briefly(mm, mocker, iterations=3)

    assert sent == [("in_progress", None), (state, reason)]


@pytest.mark.asyncio
async def test_bad_weather_before_the_task_is_not_its_reason(mocker) -> None:
    async def fail(*args, **kwargs) -> None:
        raise exc.FocusError("No focus.")

    mm, obs = _overrun_mastermind(mocker, fail, allowed_overrun=300)
    await mm._on_bad_weather(BadWeatherEvent(), "weather")
    await _run_briefly(mm, mocker, iterations=3)

    assert obs.failure_reason == "Focusing failed"


@pytest.mark.asyncio
async def test_completed_in_bad_weather_has_no_reason(mocker) -> None:
    async def run(*args, **kwargs) -> None:
        await mm._on_bad_weather(BadWeatherEvent(), "weather")

    mm, obs = _overrun_mastermind(mocker, run, allowed_overrun=300)
    await _run_briefly(mm, mocker, iterations=3)

    assert obs.state == ObservationState.COMPLETED
    assert obs.failure_reason is None


@pytest.mark.asyncio
async def test_mastermind_listens_for_bad_weather(mocker) -> None:
    mocker.patch("pyobs.modules.Module.open", new=AsyncMock())
    mm = make_mastermind()
    mm._comm.register_event = AsyncMock()
    mm._comm.set_state = AsyncMock()

    await mm.open()

    mm._comm.register_event.assert_any_await(BadWeatherEvent, mm._on_bad_weather)


@pytest.mark.parametrize(
    "error, reason",
    [
        (exc.ParkError("x"), "Telescope or another device could not be moved"),
        (exc.PointingLimitError("x"), "Target is outside the limits of the telescope"),
        (exc.RemoteTimeoutError("x"), "A module did not respond"),
        (exc.ForbiddenError("x"), "Internal error"),
        (exc.UnclassifiedError("x"), "Internal error"),
    ],
)
def test_failure_reason_of_an_error(error, reason) -> None:
    assert failure_reason(error) == reason


# ── ETA ──────────────────────────────────────────────────────────────────────


class EstimatedTask(LateStartTask):
    """Task whose estimated duration differs from its duration field, like a script-based task."""

    def estimate_duration(self, time: Time | None = None, instrument_capabilities=None) -> float:
        return 945.0


class FailingEstimateTask(LateStartTask):
    def estimate_duration(self, time: Time | None = None, instrument_capabilities=None) -> float:
        raise ValueError("boom")


@pytest.mark.asyncio
async def test_run_thread_eta_uses_estimated_duration(mocker) -> None:
    # MONET/N 2026-12-21: ETA from task.duration (1800 s) instead of the scheduler's estimate (945 s)
    # stretched the running observation over the next ones in the schedule
    mm, obs = _overrun_mastermind(mocker, None, allowed_overrun=None)
    obs.task = EstimatedTask(id=1, name="ngc", duration=1800.0)
    before = Time.now()

    await _run_briefly(mm, mocker, iterations=3)

    (started,) = _sent(mm, TaskStartedEvent)
    assert abs((started.eta - before).sec - 945.0) < 5.0


def test_estimate_duration_forwards_instrument_capabilities() -> None:
    mm = make_mastermind()
    capabilities = MagicMock()
    mm._task_archive = MagicMock(spec=TaskArchive)
    mm._task_archive.get_instrument_capabilities = MagicMock(return_value=capabilities)
    seen: dict = {}

    class SpyTask(Task):
        def estimate_duration(self, time: Time | None = None, instrument_capabilities=None) -> float:
            seen["capabilities"] = instrument_capabilities
            return 50.0

    assert mm._estimate_duration(SpyTask(id=1, name="t", duration=100.0), Time.now()) == 50.0
    assert seen["capabilities"] is capabilities


def test_estimate_duration_falls_back_to_duration() -> None:
    mm = make_mastermind()
    assert mm._estimate_duration(FailingEstimateTask(id=1, name="t", duration=100.0), Time.now()) == 100.0


@pytest.mark.asyncio
async def test_next_obsnum_keeps_real_night_across_midnight(tmp_path: Path, mocker) -> None:
    observer = Observer(location=EarthLocation.from_geodetic(-76, 41.2), timezone="UTC")
    vfs = VirtualFileSystem(roots={"pyobs": {"class": "pyobs.vfs.LocalFile", "root": str(tmp_path)}})
    now = mocker.patch.object(Time, "now")
    with iers.conf.set_temp("auto_download", False):
        for timestamp, expected in [
            ("2026-10-14T21:00:00", "20261014-001"),
            ("2026-10-14T23:59:00", "20261014-002"),
            ("2026-10-15T00:01:00", "20261014-003"),
            ("2026-10-15T12:00:00", "20261015-001"),
        ]:
            now.return_value = Time(timestamp)
            mm = make_mastermind(observer=observer, vfs=vfs)
            assert await mm._next_obsnum() == expected
            night, counter = expected.split("-")
            assert await vfs.read_yaml(mm._obsnum_cache) == {"night": night, "obsnum": int(counter)}


# ── abort on shutdown and at startup ─────────────────────────────────────────


def _running(mm: Mastermind, mocker) -> Observation:
    """A Mastermind in the middle of a task, with the archive and Module.close mocked."""
    obs = make_observation(LateStartTask(id=1, name="flats", duration=60.0), start=Time.now())
    obs.state = ObservationState.IN_PROGRESS
    obs.end = Time.now() + 60.0 * u.second
    _prepare(mm, [obs])
    mm._task = obs.task
    mm._observation = obs
    mm._obsnum = "20261220-001"
    return obs


@pytest.mark.asyncio
async def test_close_aborts_running_observation_before_closing(mocker) -> None:
    mm = make_mastermind()
    obs = _running(mm, mocker)
    order = MagicMock()
    order.attach_mock(mm._observation_archive.update_observation, "update")
    order.attach_mock(mm._comm.send_event, "event")
    order.attach_mock(mocker.patch("pyobs.modules.module.Object.close", new=AsyncMock()), "close")

    await mm.close()

    assert [c[0] for c in order.mock_calls] == ["update", "event", "close"]
    assert obs.state == ObservationState.ABORTED
    assert obs.failure_reason == "Robotic system was stopped"
    assert obs.end <= Time.now()
    assert len(_sent(mm, TaskFailedEvent)) == 1
    assert mm._observation is None


@pytest.mark.asyncio
async def test_close_without_running_observation_does_nothing(mocker) -> None:
    mm = make_mastermind()
    _prepare(mm, [])

    await mm.before_close()

    mm._observation_archive.update_observation.assert_not_awaited()
    mm._comm.send_event.assert_not_awaited()


@pytest.mark.asyncio
async def test_close_survives_failing_archive(mocker) -> None:
    mm = make_mastermind()
    _running(mm, mocker)
    mm._observation_archive.update_observation = AsyncMock(side_effect=RuntimeError("portal down"))

    await mm.before_close()

    assert len(_sent(mm, TaskFailedEvent)) == 1


@pytest.mark.asyncio
async def test_close_survives_hanging_archive(mocker) -> None:
    mm = make_mastermind()
    _running(mm, mocker)
    mocker.patch("pyobs.modules.robotic.mastermind._ABORT_TIMEOUT", 0.01)

    async def hang(observation: Observation) -> None:
        await asyncio.sleep(60)

    mm._observation_archive.update_observation = hang

    await asyncio.wait_for(mm.before_close(), 5)

    assert len(_sent(mm, TaskFailedEvent)) == 1


@pytest.mark.asyncio
async def test_close_survives_failing_event(mocker) -> None:
    mm = make_mastermind()
    obs = _running(mm, mocker)
    mm._comm.send_event = AsyncMock(side_effect=RuntimeError("comm gone"))

    await mm.before_close()

    mm._observation_archive.update_observation.assert_awaited_once_with(obs)
    assert obs.state == ObservationState.ABORTED


@pytest.mark.asyncio
async def test_stale_in_progress_observation_is_aborted_at_startup(mocker) -> None:
    mm = make_mastermind()
    _prepare(mm, [])
    stale = make_observation(LateStartTask(id=1, name="flats", duration=60.0), start=Time.now() - 600 * u.second)
    stale.state = ObservationState.IN_PROGRESS
    stale.end = Time.now() + 3600 * u.second
    mm._observation_archive.get_current_observation = AsyncMock(return_value=stale)
    mm._observation_archive.get_next_observation = AsyncMock(return_value=None)

    await _run_briefly(mm, mocker, iterations=2)

    mm._observation_archive.update_observation.assert_awaited_once_with(stale)
    assert stale.state == ObservationState.ABORTED
    assert stale.failure_reason == "Robotic system was stopped"
    assert stale.end <= Time.now()
    # same observation returned again (portal cache not refreshed yet): no loop, no second update
    assert mm._observation_archive.get_current_observation.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("state", [ObservationState.PENDING, None])
async def test_startup_leaves_other_observations_alone(mocker, state) -> None:
    mm = make_mastermind()
    _prepare(mm, [])
    obs = None
    if state is not None:
        obs = make_observation(LateStartTask(id=1, name="flats", duration=60.0), start=Time.now())
        obs.state = state
    mm._observation_archive.get_current_observation = AsyncMock(return_value=obs)
    mm._observation_archive.get_next_observation = AsyncMock(return_value=None)

    await _run_briefly(mm, mocker, iterations=2)

    mm._observation_archive.update_observation.assert_not_awaited()


@pytest.mark.asyncio
async def test_failing_startup_sweep_does_not_stop_run_loop(mocker) -> None:
    mm = make_mastermind()
    _prepare(mm, [])
    mm._observation_archive.get_current_observation = AsyncMock(side_effect=RuntimeError("portal down"))
    mm._observation_archive.get_next_observation = AsyncMock(return_value=None)

    await _run_briefly(mm, mocker, iterations=3)

    assert mm._observation_archive.get_next_observation.await_count >= 1
