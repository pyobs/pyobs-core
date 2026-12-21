from unittest.mock import AsyncMock

import astropy.units as u
import numpy as np
import pytest
from astropy.table import Table

from pyobs.events import NewImageEvent
from pyobs.images import Image
from pyobs.modules.image import Seeing
from pyobs.utils.enums import ImageType
from pyobs.utils.time import Time
from pyobs.vfs import VirtualFileSystem

SCALE = 0.4  # arcsec/px


FWHM = 5.0  # px
ELLIPTICITY = 0.15


def _image(theta: float = 90.0, n: int = 10, **header) -> Image:
    """Image with n Moffat stars, their long axis at theta degrees from the x axis."""
    rng = np.random.default_rng(1)
    data = rng.normal(100.0, 2.0, (250, 250))
    yy, xx = np.mgrid[0:250, 0:250]
    x = np.array([40.3 + 45.0 * (i % 5) for i in range(n)])
    y = np.array([60.7 + 90.0 * (i // 5) for i in range(n)])

    # axes with the given geometric mean and ellipticity
    beta, t = 3.0, np.radians(theta)
    alpha = FWHM / (2.0 * np.sqrt(2.0 ** (1.0 / beta) - 1.0))
    a, b = alpha / np.sqrt(1.0 - ELLIPTICITY), alpha * np.sqrt(1.0 - ELLIPTICITY)
    for x0, y0 in zip(x, y):
        u_ = np.cos(t) * (xx - x0) + np.sin(t) * (yy - y0)
        v = -np.sin(t) * (xx - x0) + np.cos(t) * (yy - y0)
        data += 2000.0 * (1.0 + (u_ / a) ** 2 + (v / b) ** 2) ** (-beta)

    image = Image(data=data)
    for key, value in {
        "CTYPE1": "RA---TAN",
        "CTYPE2": "DEC--TAN",
        "CRPIX1": 125.0,
        "CRPIX2": 125.0,
        "CRVAL1": 0.0,
        "CRVAL2": 0.0,
        "CDELT1": -SCALE / 3600.0,
        "CDELT2": SCALE / 3600.0,
        "CUNIT1": "deg",
        "CUNIT2": "deg",
        "DATE-OBS": "2026-12-21T05:00:00",
        "AIRMASS": 2.0,
        "DATAMAX": 65535.0,
        **header,
    }.items():
        image.header[key] = value
    image.catalog = Table(
        {
            # 1-based positions
            "x": x + 1.0,
            "y": y + 1.0,
            "flux": np.full(n, 1e5),
            "ellipticity": np.full(n, ELLIPTICITY),
            "peak": np.full(n, 2000.0),
            "fluxrad50": np.full(n, 3.0),
            "flag": np.zeros(n, dtype=int),
        }
    )
    return image


def _seeing(image: Image, **kwargs) -> Seeing:
    seeing = Seeing(**kwargs)
    seeing._vfs = AsyncMock(spec=VirtualFileSystem)
    seeing._vfs.read_image.return_value = image
    seeing._publisher = AsyncMock()
    return seeing


@pytest.mark.asyncio
async def test_publishes_median_of_selected_stars() -> None:
    image = _image()
    # saturated, flagged and elongated stars must be ignored
    image.catalog["peak"][0] = 60000.0
    image.catalog["flag"][1] = 1
    image.catalog["ellipticity"][2] = 0.9
    seeing = _seeing(image)

    assert await seeing.process_image("image.fits")

    result = seeing._publisher.call_args.kwargs
    assert result["n_stars"] == 7
    assert result["fwhm"] == pytest.approx(FWHM * SCALE, rel=0.02)
    assert result["fwhm_zenith"] == pytest.approx(result["fwhm"] / 2.0**0.6)
    assert result["seeing"] == result["fwhm_zenith"]
    assert result["hfd"] == pytest.approx(6.0 * SCALE)
    assert result["ellipticity"] == pytest.approx(ELLIPTICITY, abs=0.02)
    assert result["time"] == "2026-12-21T05:00:00"
    # no location configured
    assert result["elongation_angle"] is None


@pytest.mark.asyncio
async def test_fits_only_the_brightest_stars() -> None:
    seeing = _seeing(_image(), max_stars=6)
    assert await seeing.process_image("image.fits")
    assert seeing._publisher.call_args.kwargs["n_stars"] == 6


@pytest.mark.asyncio
async def test_too_few_stars() -> None:
    seeing = _seeing(_image(n=3))
    assert not await seeing.process_image("image.fits")
    seeing._publisher.assert_not_called()


@pytest.mark.asyncio
async def test_elongation_angle_relative_to_vertical() -> None:
    # at the equator, a target on the meridian north of the zenith has the zenith due south
    location = {"longitude": 0.0, "latitude": 0.0, "elevation": 0.0}
    header = {"DATE-OBS": "2026-03-21T00:00:00", "CRVAL2": 30.0}
    header["CRVAL1"] = float(Time(header["DATE-OBS"]).sidereal_time("apparent", longitude=0 * u.deg).deg)

    for theta, expected in ((90.0, 0.0), (0.0, 90.0)):
        seeing = _seeing(_image(theta=theta, **header), location=location, timezone="utc")
        await seeing.process_image("image.fits")
        angle = seeing._publisher.call_args.kwargs["elongation_angle"]
        assert abs(angle) == pytest.approx(expected, abs=1.0)


@pytest.mark.asyncio
async def test_only_object_frames_from_sources_are_queued() -> None:
    seeing = _seeing(_image(), sources="camera")

    assert not await seeing.process_new_image_event(NewImageEvent("a.fits", ImageType.FOCUS), "camera")
    assert not await seeing.process_new_image_event(NewImageEvent("b.fits", ImageType.OBJECT), "other")
    for i in range(7):
        assert await seeing.process_new_image_event(NewImageEvent(f"{i}.fits", ImageType.OBJECT), "camera")

    # oldest images are dropped
    assert seeing._queue.qsize() == 5
    assert seeing._queue.get_nowait() == "2.fits"
