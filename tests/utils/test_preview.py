from __future__ import annotations

import io

import numpy as np
import PIL.Image
import pytest
from astropy.io import fits
from astropy.table import Table

from pyobs.images import Image
from pyobs.utils.preview import render_preview


def decode(jpeg: bytes) -> np.ndarray:
    im = PIL.Image.open(io.BytesIO(jpeg))
    assert im.format == "JPEG"
    return np.asarray(im).astype(float)


def gradient(ny: int, nx: int) -> np.ndarray:
    """Dark in the first row, bright in the last one."""
    return np.repeat(np.linspace(100, 1000, ny)[:, None], nx, axis=1).astype(np.uint16)


@pytest.mark.parametrize(
    "shape, expected",
    [
        ((1000, 2000), (400, 800)),
        ((2000, 1000), (800, 400)),
        ((1003, 1777), (452, 800)),
        ((4096, 4096), (800, 800)),
        # not enlarged
        ((300, 500), (300, 500)),
        ((800, 800), (800, 800)),
        # extremely narrow
        ((3, 5000), (1, 800)),
    ],
)
def test_size(shape: tuple[int, int], expected: tuple[int, int]) -> None:
    assert decode(render_preview(Image(gradient(*shape)), size=800)).shape == expected


def test_first_row_is_at_the_bottom() -> None:
    out = decode(render_preview(Image(gradient(1000, 1000)), size=200))
    assert out[-10:].mean() < 30
    assert out[:10].mean() > 225


def test_cuts_ignore_outliers() -> None:
    data = np.random.default_rng(1).normal(1000, 10, (500, 500)).astype(np.float32)
    data[100, 100] = 60000
    assert 100 < decode(render_preview(Image(data), size=250)).mean() < 155


def test_nan_only_affects_its_own_pixel() -> None:
    data = gradient(1000, 1000).astype(np.float32)
    clean = decode(render_preview(Image(data.copy()), size=100))
    data[900, 500] = np.nan
    data[800, 500] = np.inf
    out = decode(render_preview(Image(data), size=100))
    assert np.abs(out - clean).max() < 15


@pytest.mark.parametrize("value", [0.0, 1000.0, np.nan])
def test_constant_image(value: float) -> None:
    assert decode(render_preview(Image(np.full((100, 100), value, dtype=np.float32)))).shape == (100, 100)


def test_input_is_not_changed() -> None:
    data = np.full((50, 50), np.nan, dtype=np.float32)
    render_preview(Image(data))
    assert np.isnan(data).all()


def test_big_endian_data_as_read_from_fits() -> None:
    data = gradient(200, 200)
    out = decode(render_preview(Image.from_bytes(Image(data).to_bytes())))
    assert np.array_equal(out, decode(render_preview(Image(data))))


def test_color() -> None:
    data = np.zeros((3, 100, 200), dtype=np.uint16)
    data[0, 50:] = 1000
    out = decode(render_preview(Image(data)))
    assert out.shape == (100, 200, 3)
    # red in the last rows, which are at the top
    assert out[10, 100, 0] > 200 and out[10, 100, 2] < 50
    assert out[90, 100].max() < 50


def test_stack_shows_last_frame() -> None:
    data = np.zeros((3, 100, 100), dtype=np.uint16)
    data[-1] = gradient(100, 100)
    image = Image(data)
    image.header["CTYPE3"] = "FRAME"
    out = decode(render_preview(image))
    assert np.array_equal(out, decode(render_preview(Image(gradient(100, 100)))))


@pytest.mark.parametrize("color", [False, True])
def test_trimsec(color: bool) -> None:
    data = np.full((100, 120), 500, dtype=np.uint16)
    header = fits.Header()
    header["TRIMSEC"] = "[11:110,1:90]"
    # a catalog must not get in the way
    image = Image(np.stack([data] * 3) if color else data, header=header, catalog=Table({"x": [1.0]}))
    assert decode(render_preview(image)).shape[:2] == (90, 100)


def test_unknown_shape_raises() -> None:
    with pytest.raises(ValueError):
        render_preview(Image(np.zeros(100)))


def test_size_none_keeps_full_resolution() -> None:
    assert decode(render_preview(Image(gradient(1000, 1200)), size=None)).shape == (1000, 1200)


def test_invalid_size_raises() -> None:
    with pytest.raises(ValueError):
        render_preview(Image(gradient(10, 10)), size=0)


def test_manual_cuts() -> None:
    data = np.full((20, 20), 500.0, dtype=np.float32)
    out = decode(render_preview(Image(data), size=None, vmin=0.0, vmax=1000.0))
    assert 125 <= out.mean() <= 131


def test_single_sided_cuts() -> None:
    data = gradient(100, 100).astype(np.float32)
    out_lo = decode(render_preview(Image(data), size=None, vmin=0.0))
    out_hi = decode(render_preview(Image(data), size=None, vmax=2000.0))
    assert out_lo.shape == (100, 100)
    assert out_hi.shape == (100, 100)
    assert out_hi[:10].mean() < 150
