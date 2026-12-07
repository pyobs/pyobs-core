from __future__ import annotations

import numpy as np
import pytest
from astropy.table import Table, vstack

from pyobs.images import Image
from pyobs.images.processors.detection import SourceDetection
from pyobs.utils.focusseries import PhotometryFocusSeries


def _catalog(radius: float, n: int = 20, rng: np.random.Generator | None = None) -> Table:
    """n stars with the given radius plus hot pixels with tiny FWHM and radius."""
    rng = np.random.default_rng(1) if rng is None else rng
    stars = Table(
        {
            "fluxrad50": radius + rng.normal(0, 0.05 * radius, n),
            "fwhm": 2.35 * radius + rng.normal(0, 0.1, n),
            "ellipticity": rng.uniform(0, 0.2, n),
            "peak": rng.uniform(50, 500, n),
        }
    )
    hot = Table({"fluxrad50": [0.4] * 50, "fwhm": [1.7] * 50, "ellipticity": [0.0] * 50, "peak": [5000.0] * 50})
    return vstack([stars, hot])


class _Detection(SourceDetection):
    """Returns the given catalogs in order."""

    def __init__(self, catalogs: list[Table]) -> None:
        super().__init__()
        self._catalogs = catalogs

    async def __call__(self, image: Image) -> Image:
        out = image.copy()
        out.catalog = self._catalogs.pop(0)
        return out


def _series(catalogs: list[Table], **kwargs: object) -> PhotometryFocusSeries:
    return PhotometryFocusSeries(source_detection=_Detection(catalogs), **kwargs)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_analyse_image_ignores_hot_pixels() -> None:
    series = _series([_catalog(3.0)])
    await series.analyse_image(Image(np.zeros((10, 10))), 10.0)
    assert series._data[0]["r"] == pytest.approx(3.0, abs=0.1)
    assert series._data[0]["rerr"] < 0.5


@pytest.mark.asyncio
async def test_analyse_image_radius_column() -> None:
    series = _series([_catalog(3.0)], radius_column="fwhm")
    await series.analyse_image(Image(np.zeros((10, 10))), 10.0)
    assert series._data[0]["r"] == pytest.approx(2.35 * 3.0, abs=0.2)


@pytest.mark.asyncio
async def test_analyse_image_min_peak() -> None:
    series = _series([_catalog(3.0)], min_fwhm=None, min_peak=1000)
    await series.analyse_image(Image(np.zeros((10, 10))), 10.0)
    assert series._data[0]["r"] == pytest.approx(0.4)  # only the hot pixels are left


@pytest.mark.asyncio
async def test_analyse_image_too_few_sources() -> None:
    series = _series([_catalog(3.0, n=2)])
    with pytest.raises(ValueError):
        await series.analyse_image(Image(np.zeros((10, 10))), 10.0)
    assert series._data == []


@pytest.mark.asyncio
async def test_fit_focus() -> None:
    rng = np.random.default_rng(2)
    focus = np.linspace(9.5, 10.5, 11)
    series = _series([_catalog(float(2 * np.hypot((f - 10.05) / 0.3, 1)), rng=rng) for f in focus])
    for f in focus:
        await series.analyse_image(Image(np.zeros((10, 10))), float(f))
    foc, err = series.fit_focus()
    assert foc == pytest.approx(10.05, abs=0.03)
    assert 0 < err < 0.1


def test_fit_focus_needs_four_points() -> None:
    series = _series([])
    series._data = [{"focus": f, "r": 3.0, "rerr": 0.1} for f in (9.9, 10.0, 10.1)]
    with pytest.raises(ValueError):
        series.fit_focus()
