"""Small JPEG previews of images, for showing them outside of pyobs, e.g. in the app."""

from __future__ import annotations

import io
from typing import TYPE_CHECKING, Any

import numpy as np
from numpy.typing import NDArray

from pyobs.utils.fits import parse_section_bounds
from pyobs.utils.stretch import StretchParams, compute_cuts, downsample, stretch_to_uint8

if TYPE_CHECKING:
    from pyobs.images import Image

# same cuts as the previews of pyobs-archive, so that both look alike
_CUTS = StretchParams(cuts="percentile", lo=5, hi=95)


def _display_data(image: Image) -> NDArray[Any]:
    """Returns the exposed part of an image as 2D array, or as 3D array with the colour as last axis.

    Args:
        image: Image to get data from.

    Returns:
        Data to show.

    Raises:
        ValueError: If the image has no data or a shape that cannot be shown.
    """
    data = image.data
    if data.ndim == 3 and not image.is_color:
        # a stack of frames, show the last one
        data = data[-1]
    if data.ndim not in (2, 3) or data.size == 0:
        raise ValueError(f"Cannot show image data of shape {data.shape}.")

    # not Image.trim(), which copies everything, and refuses images with a catalog
    bounds = parse_section_bounds(image.header, "TRIMSEC")
    if bounds is not None:
        x0, x1, y0, y1 = bounds
        data = data[..., y0:y1, x0:x1]
        if data.size == 0:
            raise ValueError("TRIMSEC is outside of the image.")

    return np.moveaxis(data, 0, -1) if data.ndim == 3 else data


def render_preview(image: Image, size: int = 800, quality: int = 85) -> bytes:
    """Renders an image as a small JPEG, with the first row at the bottom.

    This can take a while for large images, so call it in a thread.

    Args:
        image: Image to render.
        size: Length of the longest side in pixels. Smaller images are not enlarged.
        quality: JPEG quality, 1 to 95.

    Returns:
        The encoded JPEG.

    Raises:
        ValueError: If the image cannot be shown.
    """
    import PIL.Image

    data = _display_data(image)

    # cuts come from single pixels, since binning reduces the noise
    low, high = compute_cuts(data, _CUTS)

    # a single bad pixel would spoil its whole block when binning
    if np.issubdtype(data.dtype, np.floating) and not np.isfinite(data).all():
        data = np.nan_to_num(data, nan=low, posinf=high, neginf=low)

    # bin as far as possible, the rest is up to Pillow
    height, width = data.shape[:2]
    factor = max(1, min(max(height, width) // size, height, width))
    pixels = stretch_to_uint8(downsample(data, factor), StretchParams(cuts="manual", lo=low, hi=high))

    # FITS counts rows from the bottom, JPEG from the top
    im = PIL.Image.fromarray(np.ascontiguousarray(pixels[::-1]))
    scale = size / max(height, width)
    if scale < 1:
        shape = (max(1, round(width * scale)), max(1, round(height * scale)))
        im = im.resize(shape, PIL.Image.Resampling.LANCZOS)

    with io.BytesIO() as bio:
        im.save(bio, format="JPEG", quality=quality)
        return bio.getvalue()


__all__ = ["render_preview"]
