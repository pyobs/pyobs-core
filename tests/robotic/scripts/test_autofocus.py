from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from pyobs.robotic.instruments import (
    DomeCapability,
    Instrument,
    InstrumentCapabilities,
    RoofCapability,
    TelescopeCapability,
)
from pyobs.robotic.scheduler.targets import SiderealTarget
from pyobs.robotic.scripts.imaging.autofocus import AutoFocusScript
from pyobs.robotic.storage.lco.scripts.autofocus import LcoAutoFocusScript
from pyobs.robotic.task import TaskData
from pyobs.utils.enums import MotionStatus
from tests.helpers import isinstance_class, make_proxy_cm


def make_script(**kwargs) -> AutoFocusScript:
    return AutoFocusScript.model_validate(kwargs, context={"comm": MagicMock()})


def make_task(target=None) -> TaskData:
    task = MagicMock()
    task.target = target
    return TaskData(task=task)


def make_telescope(ready=True, is_motion=True, status=MotionStatus.TRACKING) -> MagicMock:
    from pyobs.interfaces import IMotion, IPointingRaDec, IReady, ITelescope, MotionState
    from pyobs.interfaces.IReady import ReadyState

    interfaces = [IPointingRaDec, ITelescope]
    if is_motion:
        interfaces.append(IMotion)

    tel = MagicMock(spec=interfaces)
    states = {IReady: ReadyState(ready=ready), IMotion: MotionState(status=status)}
    tel.get_state = MagicMock(side_effect=lambda interface: states[interface])
    tel.move_radec = AsyncMock()
    tel.stop_motion = AsyncMock()
    tel.__class__ = isinstance_class("Telescope", interfaces)
    return tel


def make_autofocus() -> MagicMock:
    from pyobs.interfaces import IAutoFocus

    af = MagicMock(spec=[IAutoFocus])
    af.auto_focus = AsyncMock()
    return af


def set_proxies(script: AutoFocusScript, telescope: MagicMock, autofocus: MagicMock) -> None:
    script._comm.proxy = MagicMock(
        side_effect=lambda name, _: make_proxy_cm(autofocus if name == "autofocus" else telescope)
    )
    script._comm.safe_proxy = script._comm.proxy


# ── can_run ───────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_can_run_true_when_ready() -> None:
    script = make_script()
    telescope = make_telescope(ready=True)
    script._comm.has_proxy = AsyncMock(return_value=True)
    script._comm.safe_proxy = MagicMock(return_value=make_proxy_cm(telescope))
    target = SiderealTarget(name="Vega", ra=279.23, dec=38.78)
    assert await script.can_run(make_task(target=target)) is True


@pytest.mark.asyncio
async def test_can_run_false_when_no_data() -> None:
    script = make_script()
    assert await script.can_run(None) is False


@pytest.mark.asyncio
async def test_can_run_false_when_no_target() -> None:
    script = make_script()
    assert await script.can_run(make_task(target=None)) is False


@pytest.mark.asyncio
async def test_can_run_false_when_autofocus_unavailable() -> None:
    script = make_script()
    script._comm.has_proxy = AsyncMock(return_value=False)
    target = SiderealTarget(name="Vega", ra=279.23, dec=38.78)
    assert await script.can_run(make_task(target=target)) is False


@pytest.mark.asyncio
async def test_can_run_false_when_telescope_not_ready() -> None:
    script = make_script()
    telescope = make_telescope(ready=False)
    script._comm.has_proxy = AsyncMock(return_value=True)
    script._comm.safe_proxy = MagicMock(return_value=make_proxy_cm(telescope))
    target = SiderealTarget(name="Vega", ra=279.23, dec=38.78)
    assert await script.can_run(make_task(target=target)) is False


# ── run ───────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_run_raises_when_no_data() -> None:
    script = make_script()
    await script.run(None)  # should return without error


@pytest.mark.asyncio
async def test_run_raises_when_no_target() -> None:
    script = make_script()
    data = make_task(target=None)
    with pytest.raises(ValueError, match="No target"):
        await script.run(data)


@pytest.mark.asyncio
async def test_run_moves_telescope_and_focuses() -> None:
    script = make_script(count=3, step=0.1, exposure_time=2.0)
    telescope = make_telescope()
    autofocus = make_autofocus()

    set_proxies(script, telescope, autofocus)

    target = SiderealTarget(name="Vega", ra=279.23, dec=38.78)
    data = make_task(target=target)

    await script.run(data)

    telescope.move_radec.assert_called_once()
    autofocus.auto_focus.assert_called_once_with(3, 0.1, 2.0)
    telescope.stop_motion.assert_called_once()


@pytest.mark.asyncio
async def test_run_stops_telescope_after_failure() -> None:
    """Telescope is stopped even if auto_focus raises."""
    script = make_script()
    telescope = make_telescope()
    autofocus = make_autofocus()
    autofocus.auto_focus = AsyncMock(side_effect=RuntimeError("focus failed"))

    set_proxies(script, telescope, autofocus)

    target = SiderealTarget(name="Vega", ra=279.23, dec=38.78)
    data = make_task(target=target)

    with pytest.raises(RuntimeError, match="focus failed"):
        await script.run(data)

    telescope.stop_motion.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [MotionStatus.INITIALIZING, MotionStatus.PARKING, MotionStatus.PARKED])
async def test_run_does_not_interrupt_park_or_init(status: MotionStatus) -> None:
    """Bad weather parks the telescope and lets the running focus series fail, which must not abort the parking."""
    script = make_script()
    telescope = make_telescope(status=status)
    autofocus = make_autofocus()
    autofocus.auto_focus = AsyncMock(side_effect=RuntimeError("focus failed"))
    set_proxies(script, telescope, autofocus)

    with pytest.raises(RuntimeError, match="focus failed"):
        await script.run(make_task(target=SiderealTarget(name="Vega", ra=279.23, dec=38.78)))

    telescope.stop_motion.assert_not_called()


@pytest.mark.asyncio
async def test_run_failing_stop_does_not_replace_original_error() -> None:
    script = make_script()
    telescope = make_telescope()
    telescope.stop_motion.side_effect = RuntimeError("telescope gone")
    autofocus = make_autofocus()
    autofocus.auto_focus = AsyncMock(side_effect=ValueError("focus failed"))
    set_proxies(script, telescope, autofocus)

    with pytest.raises(ValueError, match="focus failed"):
        await script.run(make_task(target=SiderealTarget(name="Vega", ra=279.23, dec=38.78)))


@pytest.mark.asyncio
@pytest.mark.parametrize("status, stops", [(MotionStatus.TRACKING, 1), (MotionStatus.PARKING, 0)])
@pytest.mark.parametrize("fails", [False, True])
async def test_lco_script_stops_unless_parking(
    status: MotionStatus, stops: int, fails: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    telescope = make_telescope(status=status)
    autofocus = make_autofocus()
    if fails:
        autofocus.auto_focus = AsyncMock(side_effect=RuntimeError("focus failed"))
    script = LcoAutoFocusScript.model_construct(telescope="telescope", autofocus="autofocus")
    request = MagicMock()
    request.configurations[0].acquisition_config = None
    object.__setattr__(script, "request", request)
    comm = MagicMock()
    comm.proxy = MagicMock(side_effect=lambda name, _: make_proxy_cm(autofocus if name == "autofocus" else telescope))
    monkeypatch.setattr(LcoAutoFocusScript, "comm", comm, raising=False)

    if fails:
        with pytest.raises(RuntimeError, match="focus failed"):
            await script.run(None)
    else:
        await script.run(None)

    assert telescope.stop_motion.await_count == stops


# ── estimate_duration ────────────────────────────────────────────────────────


def test_estimate_duration_falls_back_without_capabilities() -> None:
    script = make_script(count=3, exposure_time=2.0)
    assert script.estimate_duration(None) == 8 * (2.0 + 5.0) + 60.0


def test_estimate_duration_uses_real_slew_rate_when_available() -> None:
    script = make_script(count=3, exposure_time=2.0)
    telescope_capability = TelescopeCapability(module_name="telescope", slew_rate_deg_per_s=3.0)
    capabilities = InstrumentCapabilities([Instrument(telescope=telescope_capability)])
    data = TaskData(task=MagicMock(), instrument_capabilities=capabilities)

    duration = script.estimate_duration(data)
    slew_time = telescope_capability.estimate_slew_time_s()
    assert slew_time is not None

    assert duration == 8 * (2.0 + 5.0) + slew_time
    assert duration != 8 * (2.0 + 5.0) + 60.0  # sanity: the real rate actually changed the estimate


def test_estimate_duration_falls_back_when_telescope_module_not_matched() -> None:
    script = make_script(count=3, exposure_time=2.0)
    capabilities = InstrumentCapabilities(
        [Instrument(telescope=TelescopeCapability(module_name="a-different-telescope", slew_rate_deg_per_s=3.0))]
    )
    data = TaskData(task=MagicMock(), instrument_capabilities=capabilities)

    assert script.estimate_duration(data) == 8 * (2.0 + 5.0) + 60.0


def test_estimate_duration_uses_dome_rotate_time_when_slower() -> None:
    script = make_script(count=3, exposure_time=2.0, dome="dome1")
    telescope_capability = TelescopeCapability(module_name="telescope", slew_rate_deg_per_s=3.0)  # 30.0s
    dome_capability = DomeCapability(module_name="dome1", rotate_rate_deg_per_s=1.0)  # 90.0s, slower
    capabilities = InstrumentCapabilities([Instrument(telescope=telescope_capability, dome=dome_capability)])
    data = TaskData(task=MagicMock(), instrument_capabilities=capabilities)

    duration = script.estimate_duration(data)

    assert duration == 8 * (2.0 + 5.0) + dome_capability.estimate_rotate_time_s()


def test_estimate_duration_uses_roof_open_close_time_when_slower() -> None:
    script = make_script(count=3, exposure_time=2.0, roof="roof1")
    telescope_capability = TelescopeCapability(module_name="telescope", slew_rate_deg_per_s=3.0)  # 30.0s
    roof_capability = RoofCapability(module_name="roof1", open_close_time_s=90.0)  # slower
    capabilities = InstrumentCapabilities([Instrument(telescope=telescope_capability, roof=roof_capability)])
    data = TaskData(task=MagicMock(), instrument_capabilities=capabilities)

    duration = script.estimate_duration(data)

    assert duration == 8 * (2.0 + 5.0) + 90.0


def test_estimate_duration_overhead_per_step_is_configurable() -> None:
    script = make_script(count=3, exposure_time=2.0, overhead_per_step=1.5)
    assert script.estimate_duration(None) == 8 * (2.0 + 1.5) + 60.0


def test_estimate_duration_without_overhead() -> None:
    script = make_script(count=3, exposure_time=2.0, overhead_per_step=0.0)
    assert script.estimate_duration(None) == 8 * 2.0 + 60.0


def test_estimate_duration_counts_both_sides_of_the_series_plus_final_image() -> None:
    # count=5 means 11 series images (5 on each side of the guess) plus the final image
    script = make_script(count=5, exposure_time=2.0, overhead_per_step=5.0)
    assert script.estimate_duration(None) == 12 * (2.0 + 5.0) + 60.0
