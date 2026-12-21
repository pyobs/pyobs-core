import logging

import numpy as np
import pytest
from scipy.signal.windows import gaussian

from pyobs.images import Image
from pyobs.images.meta import PixelOffsets
from pyobs.images.processors.offsets import ProjectedOffsets


@pytest.mark.asyncio
async def test_reset(caplog):
    offsets = ProjectedOffsets()
    offsets._ref_image = np.zeros((2, 2))

    with caplog.at_level(logging.INFO):
        await offsets.reset()

    assert offsets._ref_image is None


def test_gaussian():
    np.testing.assert_array_equal(ProjectedOffsets._gaussian([2, 1, 1], np.array(1.0)), np.array(2.0))


def test_gaussian_fit(mocker):
    mocker.patch("pyobs.images.processors.offsets.ProjectedOffsets._gaussian", return_value=np.ones((4, 1)))
    gaussian_params = [2, 1, 1]

    err = ProjectedOffsets._gaussian_fit(gaussian_params, np.zeros((4, 1)), np.zeros((4, 1)))
    assert err == 4.0


def test_calc_1d_offset():
    signal = gaussian(20, 5.0, sym=True)
    ref_data = np.pad(signal, (5, 0), mode="constant", constant_values=0)
    img_data = np.pad(signal, (0, 5), mode="constant", constant_values=0)  # Pad behind signal, to match data length

    shift = ProjectedOffsets._calc_1d_offset(ref_data, img_data, fit_width=15)

    np.testing.assert_almost_equal(shift, 5.0, decimal=4)


def test_subtract_sky_constant():
    data = np.ones(30)

    subtracted_data = ProjectedOffsets._subtract_sky(data)
    np.testing.assert_array_almost_equal(subtracted_data, np.zeros(30), decimal=4)


def test_remove_background():
    data = np.full((128, 128), 1000.0)
    data += np.random.default_rng(0).normal(0.0, 5.0, data.shape)
    data[60:64, 60:64] += 500.0
    data[0, 0] = np.nan

    stars = ProjectedOffsets._remove_background(data)

    assert np.count_nonzero(stars) == 16
    np.testing.assert_allclose(stars[60:64, 60:64], 500.0, rtol=0.05)


def test_process_axis_collapse(mocker):
    offsets = ProjectedOffsets(background_2d=True)
    mocker.patch.object(ProjectedOffsets, "_remove_background", side_effect=lambda data: data)

    result = offsets._process(Image(data=np.ones((10, 10))))

    np.testing.assert_array_equal(result[0], np.ones(10) * 10)
    np.testing.assert_array_equal(result[1], np.ones(10) * 10)


def test_process_invalid_timsec():
    offsets = ProjectedOffsets()

    image = Image(data=np.ones((10, 10)))
    image.header["TRIMSEC"] = "INVALID"

    with pytest.raises(ValueError):
        offsets._process(image)


def test_process_valid_timsec(mocker):
    offsets = ProjectedOffsets(background_2d=True)
    mocker.patch.object(ProjectedOffsets, "_remove_background", side_effect=lambda data: data)

    image = Image(data=np.ones((10, 10)))
    image.header["TRIMSEC"] = "[2:9,2:9]"

    result = offsets._process(image)

    np.testing.assert_array_equal(result[0], np.ones(8) * 8)
    np.testing.assert_array_equal(result[1], np.ones(8) * 8)


@pytest.mark.parametrize("background_2d", [False, True])
def test_process_sky_subtraction_option(mocker, background_2d):
    offsets = ProjectedOffsets(background_2d=background_2d)
    sky_1d = mocker.patch.object(ProjectedOffsets, "_subtract_sky", return_value=np.ones(10))
    sky_2d = mocker.patch.object(ProjectedOffsets, "_remove_background", return_value=np.ones((10, 10)))

    offsets._process(Image(data=np.ones((10, 10))))

    assert sky_2d.called == background_2d
    assert sky_1d.called != background_2d


def test_calc_1d_offset_no_signal():
    assert ProjectedOffsets._calc_1d_offset(np.zeros(20), np.ones(20)) is None


@pytest.mark.asyncio
async def test_call_ref(mocker, caplog):
    offsets = ProjectedOffsets()
    mocker.patch.object(offsets, "_process", return_value=(np.ones(10) * 10, np.ones(10) * 10))
    image = Image(data=np.ones((10, 10)))

    with caplog.at_level(logging.INFO):
        assert await offsets(image) == image

    np.testing.assert_array_equal(offsets._ref_image[0], np.ones(10) * 10)
    np.testing.assert_array_equal(offsets._ref_image[1], np.ones(10) * 10)
    assert caplog.messages[0] == "Initialising auto-guiding with new image..."


@pytest.mark.asyncio
async def test_call_no_corr(mocker, caplog):
    offsets = ProjectedOffsets()
    offsets._ref_image = (np.ones(10) * 10, np.ones(10) * 10)
    mocker.patch.object(offsets, "_process", return_value=(np.ones(10) * 10, np.ones(10) * 10))
    mocker.patch.object(offsets, "_calc_1d_offset", return_value=None)
    image = Image(data=np.ones((10, 10)))

    with caplog.at_level(logging.INFO):
        assert await offsets(image) == image

    assert caplog.messages[0] == "Perform auto-guiding on new image..."
    assert caplog.messages[1] == "Could not correlate peaks."


@pytest.mark.asyncio
async def test_call(mocker):
    offsets = ProjectedOffsets()
    offsets._ref_image = (np.ones(10) * 10, np.ones(10) * 10)

    mocker.patch.object(offsets, "_process", return_value=(np.ones(10) * 10, np.ones(10) * 10))
    mocker.patch.object(offsets, "_calc_1d_offset", return_value=10)
    image = Image(data=np.ones((10, 10)))

    result = await offsets(image)

    assert result.get_meta(PixelOffsets).dx == 10
    assert result.get_meta(PixelOffsets).dy == 10


def _sky_frame(sky: float, shift: tuple[int, int] = (0, 0), size: int = 512) -> Image:
    """Stars on a vignetted sky with an amplifier step. The stars move by shift=(dx, dy), everything else is fixed."""
    rng = np.random.default_rng(1)
    y, x = np.mgrid[0:size, 0:size].astype(float)

    # sky with a circular vignetted field and a second amplifier that is a bit brighter
    radius = np.hypot(x - size / 2, y - size / 2)
    background = sky * np.clip((0.6 * size - radius) / (0.1 * size), 0.02, 1.0)
    background[:, size // 2 :] *= 1.05

    stars = np.zeros((size, size))
    for sx, sy in np.random.default_rng(2).uniform(0.3 * size, 0.7 * size, (12, 2)):
        stars += 2000.0 * np.exp(-((x - sx - shift[0]) ** 2 + (y - sy - shift[1]) ** 2) / (2 * 2.0**2))

    return Image(data=100.0 + rng.poisson(background + stars).astype(float))


@pytest.mark.asyncio
@pytest.mark.parametrize("sky", [30.0, 1500.0, 5000.0])
async def test_call_bright_vignetted_sky(sky):
    """A dark reference must still give the correct offset in twilight."""
    offsets = ProjectedOffsets(background_2d=True)
    await offsets(_sky_frame(30.0))

    result = await offsets(_sky_frame(sky, shift=(7, -4)))

    assert result.get_meta(PixelOffsets).dx == pytest.approx(7, abs=1)
    assert result.get_meta(PixelOffsets).dy == pytest.approx(-4, abs=1)
