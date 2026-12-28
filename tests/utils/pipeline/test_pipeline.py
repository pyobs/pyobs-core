from __future__ import annotations

import io
from typing import Any

import numpy as np
import pytest
from astropy.io import fits

from pyobs.images import Image
from pyobs.robotic.utils.archive import Archive, FrameInfo
from pyobs.utils.enums import ImageType
from pyobs.utils.pipeline import Pipeline
from pyobs.utils.time import Time


def _frame(name: str, dateobs: str, exptime: float | None) -> FrameInfo:
    info = FrameInfo()
    info.filename = name
    info.dateobs = Time(dateobs)
    info.exptime = exptime
    return info


class _FakeArchive(Archive):
    """Stub archive returning a fixed list of DARK master candidates."""

    frames: list[FrameInfo] = []

    async def list_options(self, **kwargs: Any) -> dict[str, list[Any]]:
        return {}

    async def list_frames(self, **kwargs: Any) -> list[FrameInfo]:
        return self.frames

    async def download_frames(self, frames: list[FrameInfo]) -> list[Image]:
        images = []
        for frame in frames:
            image = Image()
            image.header["FNAME"] = frame.filename
            images.append(image)
        return images


@pytest.mark.asyncio
async def test_find_master_no_exptime_sorts_by_date_only() -> None:
    archive = _FakeArchive(
        frames=[
            _frame("near.fits", "2024-01-01T12:00:00", exptime=600.0),
            _frame("far.fits", "2024-01-01T00:00:00", exptime=45.0),
        ]
    )

    result = await Pipeline.find_master(
        archive, ImageType.DARK, Time("2024-01-01T12:00:01"), "cam1", "1x1", max_days=None
    )

    assert result is not None
    assert result.header["FNAME"] == "near.fits"


@pytest.mark.asyncio
async def test_find_master_exptime_match_wins_over_closer_in_time() -> None:
    archive = _FakeArchive(
        frames=[
            _frame("time-close.fits", "2024-01-01T12:00:00", exptime=999.0),
            _frame("exptime-close.fits", "2024-01-01T00:00:00", exptime=45.0),
        ]
    )

    result = await Pipeline.find_master(
        archive,
        ImageType.DARK,
        Time("2024-01-01T12:00:01"),
        "cam1",
        "1x1",
        max_days=None,
        exptime=45.0,
    )

    assert result is not None
    assert result.header["FNAME"] == "exptime-close.fits"


@pytest.mark.asyncio
async def test_find_master_exptime_ignored_for_non_dark() -> None:
    archive = _FakeArchive(
        frames=[
            _frame("time-close.fits", "2024-01-01T12:00:00", exptime=999.0),
            _frame("exptime-close.fits", "2024-01-01T00:00:00", exptime=45.0),
        ]
    )

    # exptime is only honored for DARK -- SKYFLAT still sorts by date only
    result = await Pipeline.find_master(
        archive,
        ImageType.SKYFLAT,
        Time("2024-01-01T12:00:01"),
        "cam1",
        "1x1",
        max_days=None,
        exptime=45.0,
    )

    assert result is not None
    assert result.header["FNAME"] == "time-close.fits"


@pytest.mark.asyncio
async def test_find_master_exptime_max_drops_longer_candidates() -> None:
    archive = _FakeArchive(
        frames=[
            _frame("too-long.fits", "2024-01-01T12:00:00", exptime=900.0),
            _frame("usable.fits", "2024-01-01T00:00:00", exptime=580.0),
        ]
    )

    result = await Pipeline.find_master(
        archive,
        ImageType.DARK,
        Time("2024-01-01T12:00:01"),
        "cam1",
        "1x1",
        max_days=None,
        exptime=600.0,
        exptime_max=600.0,
    )

    assert result is not None
    assert result.header["FNAME"] == "usable.fits"


@pytest.mark.asyncio
async def test_find_master_exptime_max_none_left_returns_none() -> None:
    archive = _FakeArchive(frames=[_frame("too-long.fits", "2024-01-01T12:00:00", exptime=900.0)])

    result = await Pipeline.find_master(
        archive,
        ImageType.DARK,
        Time("2024-01-01T12:00:01"),
        "cam1",
        "1x1",
        max_days=None,
        exptime=600.0,
        exptime_max=600.0,
    )

    assert result is None


@pytest.mark.asyncio
async def test_find_master_no_candidates_returns_none() -> None:
    archive = _FakeArchive(frames=[])

    result = await Pipeline.find_master(archive, ImageType.DARK, Time("2024-01-01T12:00:01"), "cam1", "1x1")

    assert result is None


def _calib_image(name: str, value: float) -> Image:
    image = Image(data=np.full((20, 30), value, dtype=np.uint16))
    image.header["FNAME"] = f"{name}.fits.fz"
    return image


def test_combine_calib_images_has_no_uncertainty() -> None:
    images = [_calib_image(f"bias{i}", 100.0 + i) for i in range(3)]

    master = Pipeline._combine_calib_images(images)

    # the stack's scatter doubles the size of the master and is not used by anything
    assert master.safe_uncertainty is None
    assert master.data.dtype == np.float32
    assert master.header["RLEVEL"] == 1


def test_combine_calib_images_file_has_no_uncert_extension() -> None:
    images = [_calib_image(f"flat{i}", 1000.0 + i) for i in range(3)]

    master = Pipeline._combine_calib_images(images, normalize=True, method="median")

    with io.BytesIO() as bio:
        master.writeto(bio)
        bio.seek(0)
        with fits.open(bio) as hdus:
            names = [hdu.name for hdu in hdus]

    assert "UNCERT" not in names
    assert master.data.shape == (20, 30)


def test_combine_calib_images_keep_uncertainty_is_error_of_mean() -> None:
    rng = np.random.default_rng(1)
    n, sigma = 25, 4.0
    images = []
    for i in range(n):
        image = Image(data=rng.normal(1000.0, sigma, (60, 60)).astype(np.float32))
        image.header["FNAME"] = f"bias{i}.fits.fz"
        images.append(image)

    master = Pipeline._combine_calib_images(images, keep_uncertainty=True)

    # standard error of the mean (sigma / sqrt(N)), not the scatter of the stack
    assert master.safe_uncertainty is not None
    assert np.median(master.uncertainty) == pytest.approx(sigma / np.sqrt(n), rel=0.1)


def test_combine_calib_images_keep_uncertainty_file_has_uncert_extension() -> None:
    images = [_calib_image(f"bias{i}", 100.0 + i) for i in range(3)]

    master = Pipeline._combine_calib_images(images, keep_uncertainty=True)

    with io.BytesIO() as bio:
        master.writeto(bio)
        bio.seek(0)
        with fits.open(bio) as hdus:
            names = [hdu.name for hdu in hdus]

    assert "UNCERT" in names


@pytest.mark.asyncio
async def test_create_master_passes_keep_uncertainty() -> None:
    pipeline = Pipeline(steps=[])
    bias = Pipeline._combine_calib_images([_calib_image(f"b{i}", 100.0 + i) for i in range(3)])
    images = [_calib_image(f"x{i}", 1000.0 + i) for i in range(3)]

    assert (await pipeline.create_master_bias(images)).safe_uncertainty is None
    assert (await pipeline.create_master_bias(images, keep_uncertainty=True)).safe_uncertainty is not None
    assert (await pipeline.create_master_dark(images, bias, keep_uncertainty=True)).safe_uncertainty is not None
    assert (await pipeline.create_master_flat(images, bias, keep_uncertainty=True)).safe_uncertainty is not None
    assert (await pipeline.create_master_flat(images, bias)).safe_uncertainty is None


def _calib_stack(levels: list[float], noise: float = 3.0) -> list[Image]:
    """Raw frames with integer values, as from a camera."""
    rng = np.random.default_rng(1)
    images = []
    for i, level in enumerate(levels):
        image = Image(data=np.round(rng.normal(level, noise, (100, 100))).astype(np.float32))
        image.header["FNAME"] = f"raw{i}.fits"
        images.append(image)
    return images


def test_combine_calib_images_clips_bad_frame() -> None:
    master = Pipeline._combine_calib_images(_calib_stack([410.0] + [36.0] * 9))

    assert np.median(master.data) == pytest.approx(36.0, abs=0.5)


def test_combine_calib_images_clips_cosmic_ray() -> None:
    images = _calib_stack([36.0] * 10)
    assert images[3].data is not None
    images[3].data[50, 50] = 5000.0

    master = Pipeline._combine_calib_images(images)

    assert master.data[50, 50] == pytest.approx(36.0, abs=5.0)


def test_combine_calib_images_keeps_good_values() -> None:
    images = _calib_stack([36.0] * 10, noise=1.0)
    stack = np.array([image.data for image in images])
    # in some pixels most values are the same, so that their own deviation is zero
    assert np.any(np.median(np.abs(stack - np.median(stack, axis=0)), axis=0) == 0)

    master = Pipeline._combine_calib_images(images)

    changed = ~np.isclose(master.data, stack.mean(axis=0), atol=1e-3)
    assert changed.mean() < 0.005


def test_combine_calib_images_ignores_nan() -> None:
    images = _calib_stack([36.0] * 10)
    assert images[0].data is not None
    images[0].data[10, 10] = np.nan

    master = Pipeline._combine_calib_images(images)

    assert np.isfinite(master.data).all()
    assert master.data[10, 10] == pytest.approx(36.0, abs=5.0)
