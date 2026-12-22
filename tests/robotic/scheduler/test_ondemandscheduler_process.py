"""OnDemandScheduler.schedule() calculates in another process, so tasks and results have to be sent there and back."""

from __future__ import annotations

import inspect
import pickle
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import astropy.units as u
import pytest
from astroplan import Observer
from astropy.coordinates import EarthLocation
from astropy.time import TimeDelta

from pyobs.robotic import Observation, ObservationState, Project, Task
from pyobs.robotic.observation import ObservationList
from pyobs.robotic.scheduler import DataProvider, constraints, merits, targets
from pyobs.robotic.scheduler.constraints import AirmassConstraint, Constraint, MoonSeparationConstraint
from pyobs.robotic.scheduler.merits import ConstantMerit, FollowMerit, Merit, PerNightMerit
from pyobs.robotic.scheduler.observationarchiveevolution import ObservationArchiveEvolution
from pyobs.robotic.scheduler.ondemandscheduler import OnDemandScheduler
from pyobs.robotic.scheduler.targets import DynamicTarget, SiderealTarget, Target
from pyobs.robotic.scheduler.targets.picker.csvpicker import CsvPicker
from pyobs.robotic.storage.memory import MemoryObservationArchive
from pyobs.utils.time import Time
from pyobs.vfs import VirtualFileSystem

OBSERVER = Observer(location=EarthLocation.from_geodetic(lon=20.8108 * u.deg, lat=-32.3758 * u.deg, height=1798 * u.m))
START = Time("2025-11-03T22:00:00", scale="utc")
END = START + TimeDelta(2 * u.hour)
BETELGEUSE = SiderealTarget(name="Betelgeuse", ra=83.82, dec=7.41)


class Live:
    """Cannot be pickled, like a comm."""

    def __init__(self) -> None:
        self.lock = threading.Lock()


class UnpicklableMerit(ConstantMerit):
    _live: Any = None

    def model_post_init(self, context: Any) -> None:
        self._live = Live()


def _concrete(module: Any, base: type) -> Iterator[Any]:
    for name, cls in inspect.getmembers(module, inspect.isclass):
        if issubclass(cls, base) and not inspect.isabstract(cls):
            yield pytest.param(cls, id=name)


@pytest.mark.parametrize(
    "cls", [*_concrete(constraints, Constraint), *_concrete(merits, Merit), *_concrete(targets, Target)]
)
def test_can_be_pickled(cls: type[Any]) -> None:
    required = {"name": "x", "ra": 1.0, "dec": 2.0, "picker": CsvPicker(csv="/x.csv")}
    required |= {"mu": 0.5, "psi": 10.0, "tx": 1.0, "ty": 2.0}
    config = {k: v for k, v in required.items() if k in cls.model_fields}
    try:
        obj = cls.model_validate(config, context={"comm": Live(), "vfs": Live()})
    except ValueError:
        # more required fields, but the private attributes are what matters here
        obj = cls.model_construct(**config)
        obj._comm = obj._vfs = Live()  # type: ignore[assignment]
    copy = pickle.loads(pickle.dumps(obj))

    assert type(copy) is cls
    assert copy.model_dump() == obj.model_dump()
    assert copy._comm is None and copy._vfs is None
    assert obj._comm is not None and obj._vfs is not None


def make_tasks() -> list[Task]:
    rigel = SiderealTarget(name="Rigel", ra=78.63, dec=-8.20)
    return [
        Task(id="a", duration=600, priority=5, target=BETELGEUSE, merits=[PerNightMerit(count=2)]),
        Task(id="b", duration=900, priority=2, project="P", target=rigel, merits=[PerNightMerit(count=1)]),
        Task(id="c", duration=300, priority=8, target=rigel, merits=[FollowMerit(task_id="a"), PerNightMerit(count=1)]),
        Task(
            id="d",
            duration=1200,
            target=rigel,
            constraints=[AirmassConstraint(max_airmass=2.0), MoonSeparationConstraint(min_distance=10)],
            merits=[ConstantMerit(merit=1)],
        ),
        Task(id="done", duration=300, priority=50, target=rigel, merits=[PerNightMerit(count=1)]),
    ]


def summarize(observations: list[Observation]) -> list[Any]:
    return [(o.task_id, o.start.isot, o.end.isot, o.priority, o.target and o.target.model_dump()) for o in observations]


@pytest.mark.asyncio
async def test_same_schedule_as_without_process() -> None:
    tasks = make_tasks()
    projects = [Project(code="P", priority=3)]
    archive = MemoryObservationArchive()
    done = Observation(id=1, task=tasks[-1], start=START - 1 * u.hour, end=START, state=ObservationState.COMPLETED)
    await archive.add_observations(ObservationList([done]))
    scheduler = OnDemandScheduler(observer=OBSERVER, observation_archive=archive)

    evolution = ObservationArchiveEvolution(OBSERVER, archive)
    data = DataProvider(OBSERVER, evolution)
    await evolution.prefetch(tasks, START, data.night(START))
    evolution.freeze()
    expected = [o async for o in scheduler.calculate(make_tasks(), projects, START, END, data)]

    observations = [o async for o in scheduler.schedule(tasks, projects, START, END)]

    assert summarize(observations) == summarize(expected)
    assert {"a", "b", "c", "d"} == {o.task_id for o in observations}
    # these are the objects that were passed in, not copies
    assert all(any(o.task is t for t in tasks) for o in observations)


@pytest.mark.asyncio
async def test_task_that_cannot_be_pickled_is_skipped(caplog: pytest.LogCaptureFixture) -> None:
    bad = Task(id="bad", name="bad one", duration=300, priority=100, merits=[UnpicklableMerit(merit=1)])
    good = Task(id="good", duration=3600, merits=[ConstantMerit(merit=1)])
    scheduler = OnDemandScheduler(observer=OBSERVER)

    observations = [o async for o in scheduler.schedule([bad, good], [], START, END)]

    assert {o.task_id for o in observations} == {"good"}
    assert "bad one (bad), skipping it" in caplog.text


@pytest.mark.asyncio
async def test_csv_picker_is_loaded_before(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    (tmp_path / "stars.csv").write_text("name,ra,dec\nRigel,78.63,-8.20\n")
    vfs = VirtualFileSystem(roots={"test": {"class": "pyobs.vfs.LocalFile", "root": f"{tmp_path}/"}})

    def make(name: str) -> Task:
        target = {"class": f"{DynamicTarget.__module__}.DynamicTarget"}
        picker = {"class": f"{CsvPicker.__module__}.CsvPicker", "csv": f"/test/{name}.csv"}
        config = {"id": name, "duration": 3600, "target": {**target, "picker": picker}}
        return Task.model_validate(config, context={"vfs": vfs, "comm": Live()})

    scheduler = OnDemandScheduler(observer=OBSERVER)
    observations = [o async for o in scheduler.schedule([make("missing"), make("stars")], [], START, END)]

    assert {o.task_id for o in observations} == {"stars"}
    assert {o.target.name for o in observations if o.target is not None} == {"Rigel"}
    assert "(missing), skipping it" in caplog.text


@pytest.mark.asyncio
async def test_script_with_archive_can_estimate_duration() -> None:
    archive = "pyobs.robotic.utils.archive.pyobs_archive.PyobsArchive"
    script = {
        "class": "pyobs.robotic.scripts.calibration.darkbias.DarkBiasScript",
        "camera": "camera",
        "count": 10,
        "exptime": 55.0,
        "archive": {
            "class": archive,
            "url": "http://localhost/",
            "token": "x",
        },
    }
    task = Task(id="dark", duration=1, script=script)
    scheduler = OnDemandScheduler(observer=OBSERVER)
    observations = [o async for o in scheduler.schedule([task], [], START, START + TimeDelta(15 * u.minute))]
    assert (observations[0].end - observations[0].start).sec == pytest.approx(600)


@pytest.mark.asyncio
async def test_abort_ends_schedule_and_next_one_works() -> None:
    tasks = [Task(id="a", duration=300, target=BETELGEUSE, merits=[ConstantMerit(merit=1)])]
    scheduler = OnDemandScheduler(observer=OBSERVER)

    observations = []
    async for obs in scheduler.schedule(tasks, [], START, START + TimeDelta(300 * u.day)):
        observations.append(obs)
        await scheduler.abort()
    assert len(observations) == 1

    assert len([o async for o in scheduler.schedule(tasks, [], START, START + TimeDelta(10 * u.minute))]) == 2
