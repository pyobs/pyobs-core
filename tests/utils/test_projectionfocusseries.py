from __future__ import annotations

from unittest.mock import MagicMock

import numpy as np
import pytest

from pyobs.utils.focusseries import ProjectionFocusSeries


def _series(xbest: float, ybest: float, **kwargs: object) -> ProjectionFocusSeries:
    """Series with x/y FWHM following hyperbolas, small noise and much too small errors."""
    series = ProjectionFocusSeries(**kwargs)  # type: ignore[arg-type]
    rng = np.random.default_rng(1)
    for f in np.linspace(9.5, 10.5, 11):
        x = 10 * np.hypot((f - xbest) / 0.3, 1) + rng.normal(0, 0.2)
        y = 10 * np.hypot((f - ybest) / 0.3, 1) + rng.normal(0, 0.2)
        series._data.append({"focus": float(f), "x": x, "xerr": 0.01, "y": y, "yerr": 0.01})
    return series


def test_fit_focus() -> None:
    foc, err = _series(10.0, 10.0).fit_focus()
    assert foc == pytest.approx(10.0, abs=0.03)
    assert 0.0005 < err < 0.05


def test_fit_focus_error_includes_xy_difference() -> None:
    foc, err = _series(9.9, 10.1).fit_focus()
    assert foc == pytest.approx(10.0, abs=0.05)
    assert err >= 0.09  # half the x/y difference


def test_fit_focus_ignores_garbage() -> None:
    series = _series(10.0, 10.0)
    series._data[2]["x"] = 500.0
    series._data[8]["y"] = 800.0
    series._data[5]["xerr"] = float("nan")
    foc, _ = series.fit_focus()
    assert foc == pytest.approx(10.0, abs=0.03)
    assert len(series._valid_data()) == 8


def test_fit_focus_keeps_garbage_if_disabled() -> None:
    series = _series(10.0, 10.0, max_fwhm_ratio=None)
    series._data[2]["x"] = 500.0
    assert len(series._valid_data()) == 11


def test_fit_focus_needs_four_points() -> None:
    series = _series(10.0, 10.0)
    series._data = series._data[:3]
    with pytest.raises(ValueError):
        series.fit_focus()


@pytest.mark.asyncio
async def test_analyse_image_uses_config(monkeypatch: pytest.MonkeyPatch) -> None:
    series = ProjectionFocusSeries(backsub=False, xbad=[3], ybad=[5])
    clean = MagicMock(side_effect=RuntimeError("stop"))
    monkeypatch.setattr(series, "_clean", clean)
    image = MagicMock()
    image.data = np.zeros((10, 10))
    with pytest.raises(RuntimeError):
        await series.analyse_image(image, 10.0)
    assert clean.call_args.kwargs == {"backsub": False, "xbad": [3], "ybad": [5]}
