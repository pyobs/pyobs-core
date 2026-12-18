import astropy.units as u
import pytest
from astroplan import Observer

from pyobs.robotic.utils.skyflats import Scheduler
from pyobs.robotic.utils.skyflats.priorities import ConstSkyflatPriorities
from pyobs.utils.time import Time

pytest_plugins = ("pytest_asyncio",)


@pytest.mark.asyncio
async def test_scheduler():
    # init observer and time
    saao_observer = Observer(
        longitude=20.8108 * u.deg, latitude=-32.375823 * u.deg, elevation=1798.0 * u.m, timezone="UTC"
    )
    now = Time("2019-11-21T17:10:00Z")

    # have some test functions
    functions = {
        "B": " exp(-1.22034 * (h + 3.16086))",
        "V": " exp(-1.27565 * (h + 3.48265))",
        "R": " exp(-1.39148 * (h + 3.63401))",
    }

    # set constant priorities
    priorities = ConstSkyflatPriorities(priorities={("B", (1, 1)): 1, ("V", (1, 1)): 2, ("R", (1, 1)): 3})

    # create scheduler
    scheduler = Scheduler(functions, priorities, saao_observer)
    await scheduler(now)

    # test order
    assert scheduler[0].filter_name == "B"
    assert scheduler[1].filter_name == "V"
    assert scheduler[2].filter_name == "R"

    # test start/end times
    assert scheduler[0].start == 1160
    assert pytest.approx(scheduler[0].end, 0.01) == 1200.46
    assert scheduler[1].start == 1270
    assert pytest.approx(scheduler[1].end, 0.01) == 1310.59
    assert scheduler[2].start == 1330
    assert pytest.approx(scheduler[2].end, 0.01) == 1370.59


@pytest.mark.asyncio
async def test_scheduler_adds_readout_per_binning():
    observer = Observer(longitude=20.8108 * u.deg, latitude=-32.375823 * u.deg, elevation=1798.0 * u.m, timezone="UTC")
    now = Time("2019-11-21T17:10:00Z")
    functions = {"1x1": {"B": "exp(-1.22034 * (h + 3.16086))"}}
    priorities = ConstSkyflatPriorities(priorities={("B", (1, 1)): 1})

    without = Scheduler(functions, priorities, observer, count=20)
    await without(now)
    with_readout = Scheduler(functions, priorities, observer, count=20, readout={"1x1": 3.0, "2x2": 100.0})
    await with_readout(now)

    # 20 frames with 3s readout each (only the 1x1 entry is used), plus a little more, because the later frames are
    # exposed later in dusk and get longer
    duration_without = without[0].end - without[0].start
    duration_with = with_readout[0].end - with_readout[0].start
    assert 60.0 <= duration_with - duration_without < 65.0
