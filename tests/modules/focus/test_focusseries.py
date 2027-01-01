from typing import Any
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest

from pyobs.interfaces import (
    AutoFocusPoint,
    AutoFocusResult,
    AutoFocusState,
    FocuserState,
    IAutoFocus,
    IFocuser,
    IRunning,
)
from pyobs.interfaces.IRunning import RunningState
from pyobs.modules import Module
from pyobs.modules.focus.focusseries import AutoFocusSeries
from pyobs.utils import exceptions as exc
from pyobs.utils.focusseries import FocusSeries


def _series() -> AutoFocusSeries:
    return AutoFocusSeries(focuser="focuser", camera="camera", series=MagicMock(spec=FocusSeries))


@pytest.mark.asyncio
async def test_open_publishes_initial_state(mocker) -> None:
    series = _series()
    series._comm.set_state = AsyncMock()
    mocker.patch.object(Module, "open", AsyncMock())

    await series.open()

    assert series._comm.set_state.await_count == 2
    interface, state = series._comm.set_state.await_args_list[0][0]
    assert interface is IAutoFocus
    assert isinstance(state, AutoFocusState)
    assert state.points == []

    interface, state = series._comm.set_state.await_args_list[1][0]
    assert interface is IRunning
    assert isinstance(state, RunningState)
    assert state.running is False


@pytest.mark.asyncio
async def test_auto_focus_wraps_tuple_result_in_autofocusresult() -> None:
    series = _series()
    series._auto_focus = AsyncMock(return_value=(12.3, 0.05))

    result = await series.auto_focus(5, 0.1, 2.0)

    series._auto_focus.assert_awaited_once_with(5, 0.1, 2.0)
    assert result == AutoFocusResult(focus=12.3, focus_err=0.05)


@pytest.mark.asyncio
async def test_auto_focus_resets_running_flag_on_error() -> None:
    series = _series()
    series._auto_focus = AsyncMock(side_effect=ValueError("boom"))

    with pytest.raises(ValueError):
        await series.auto_focus(5, 0.1, 2.0)

    assert series._running is False


def test_focus_series_get_data_points_not_implemented() -> None:
    with pytest.raises(NotImplementedError):
        FocusSeries().get_data_points()


# ── series extension ──────────────────────────────────────────────────────────


class _Proxy:
    def __init__(self, obj: object) -> None:
        self._obj = obj

    async def __aenter__(self) -> object:
        return self._obj

    async def __aexit__(self, *args: object) -> None:
        return None


class _Hardware:
    """Fake focuser and camera."""

    def __init__(self, focus: float) -> None:
        self.focus = focus
        self.moves: list[float] = []

    def get_state(self, interface: type) -> FocuserState | None:
        return FocuserState(focus=self.focus, focus_offset=0.0) if interface is IFocuser else None

    async def set_focus(self, focus: float) -> None:
        self.focus = focus
        self.moves.append(focus)

    async def set_exposure_time(self, exposure_time: float) -> None:
        pass

    async def set_image_type(self, image_type: object) -> None:
        pass

    async def grab_data(self, broadcast: bool = False) -> str:
        return "image.fits"


class _HyperbolaSeries(FocusSeries):
    """FWHM follows a hyperbola with its minimum at best."""

    def __init__(self, best: float) -> None:
        self.best = best
        self.points: list[AutoFocusPoint] = []

    def reset(self) -> None:
        self.points = []

    async def analyse_image(self, image: object, focus_value: float) -> None:
        self.points.append(AutoFocusPoint(focus=focus_value, value=float(np.hypot(focus_value - self.best, 0.3))))

    def get_data_points(self) -> list[AutoFocusPoint]:
        return self.points

    def fit_focus(self) -> tuple[float, float]:
        focus = [p.focus for p in self.points]
        if not min(focus) < self.best < max(focus):
            raise ValueError("out of bounds")
        return self.best, 0.01


def _extension_module(best: float, **kwargs: Any) -> tuple[AutoFocusSeries, _Hardware]:
    hardware = _Hardware(10.0)
    module = AutoFocusSeries(
        focuser="focuser", camera="camera", series=_HyperbolaSeries(best), final_image=False, **kwargs
    )
    module.proxy = MagicMock(return_value=_Proxy(hardware))  # type: ignore[method-assign]
    module.safe_proxy = MagicMock(return_value=_Proxy(hardware))  # type: ignore[method-assign]
    module._do_camera_settings = AsyncMock()  # type: ignore[method-assign]
    module._comm.set_state = AsyncMock()  # type: ignore[method-assign]
    module._comm.send_event = AsyncMock()  # type: ignore[method-assign]
    module._vfs = MagicMock()
    module._vfs.read_image = AsyncMock()
    return module, hardware


@pytest.mark.asyncio
async def test_series_not_extended_if_minimum_bracketed() -> None:
    module, hardware = _extension_module(best=10.05)
    assert await module._auto_focus(3, 0.1, 1.0) == (10.05, 0.01)
    assert hardware.moves[:7] == pytest.approx([9.7, 9.8, 9.9, 10.0, 10.1, 10.2, 10.3])
    assert len(hardware.moves) == 8  # series and final focus


@pytest.mark.parametrize("best, extra", [(10.42, [10.4, 10.5]), (9.55, [9.6, 9.5])])
@pytest.mark.asyncio
async def test_series_extended_until_minimum_bracketed(best: float, extra: list[float]) -> None:
    module, hardware = _extension_module(best=best)
    assert await module._auto_focus(3, 0.1, 1.0) == (best, 0.01)
    assert hardware.moves[7:9] == pytest.approx(extra)
    assert hardware.moves[-1] == best


@pytest.mark.asyncio
async def test_series_extension_is_limited() -> None:
    module, hardware = _extension_module(best=12.0, extend=2)
    with pytest.raises(exc.FocusError):
        await module._auto_focus(3, 0.1, 1.0)
    assert hardware.moves[7:9] == pytest.approx([10.4, 10.5])
    assert hardware.moves[-1] == 10.0  # back to initial guess


@pytest.mark.asyncio
async def test_series_extension_disabled() -> None:
    module, hardware = _extension_module(best=10.42, extend=0)
    with pytest.raises(exc.FocusError):
        await module._auto_focus(3, 0.1, 1.0)
    assert len(hardware.moves) == 8


@pytest.mark.parametrize("max_error", [None, 0.01, 0.2])
@pytest.mark.asyncio
async def test_error_within_limit(max_error: float | None) -> None:
    module, hardware = _extension_module(best=10.05, max_error=max_error)
    assert await module._auto_focus(3, 0.1, 1.0) == (10.05, 0.01)
    assert hardware.moves[-1] == 10.05


@pytest.mark.asyncio
async def test_error_too_large() -> None:
    module, hardware = _extension_module(best=10.05, max_error=0.005)
    with pytest.raises(exc.FocusError, match="too large"):
        await module._auto_focus(3, 0.1, 1.0)
    assert hardware.moves[-1] == 10.0  # back to initial guess
    module._comm.send_event.assert_not_awaited()  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_timeout_scales_with_extension() -> None:
    module = _series()
    assert await module.auto_focus.timeout(module, 3, 0.1, 1.0) == pytest.approx(600 * 10 / 7)  # type: ignore[attr-defined]
    module = AutoFocusSeries(focuser="focuser", camera="camera", series=MagicMock(spec=FocusSeries), extend=0)
    assert await module.auto_focus.timeout(module, 3, 0.1, 1.0) == pytest.approx(600)  # type: ignore[attr-defined]
