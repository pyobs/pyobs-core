"""Checks on the median level of raw calibration frames, run before they are combined into a master."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

import numpy as np
import numpy.typing as npt
from scipy.ndimage import gaussian_filter, median_filter, zoom

from pyobs.images import Image
from pyobs.utils.exptime_grouping import exptimes_close

MAD_TO_SIGMA = 1.4826


def frame_level(image: Image) -> float:
    """Median of the trimmed image in ADU, NaN for an image without data."""
    data = image.trim().safe_data
    return float("nan") if data is None else float(np.median(data))


def group_statistics(levels: Sequence[float]) -> tuple[float, float]:
    """Median and robust sigma (scaled median absolute deviation) of the levels of a group."""
    values = np.asarray(levels, dtype=float)
    values = values[np.isfinite(values)]
    if values.size == 0:
        return float("nan"), float("nan")
    median = float(np.median(values))
    return median, MAD_TO_SIGMA * float(np.median(np.abs(values - median)))


def group_outliers(levels: Sequence[float], max_sigma: float = 5.0, min_offset: float = 20.0) -> list[bool]:
    """Which levels are more than max_sigma robust sigma AND more than min_offset ADU away from the group's median.

    At least half of a group lies within one MAD, so this never flags more than half of it.
    """
    median, sigma = group_statistics(levels)
    threshold = max(max_sigma * sigma, min_offset)
    return [bool(abs(level - median) > threshold) for level in levels]


def outside_limits(levels: Sequence[float], low: float, high: float) -> list[bool]:
    """Which levels are below low or above high."""
    return [bool(level < low or level > high) for level in levels]


@dataclass
class HistoryReference:
    """Level of the master of another night."""

    night: str
    level: float
    exptime: float | None = None
    reviewed: bool = False
    """A human has set this master valid again, which accepts its level."""


@dataclass
class HistoryResult:
    """Outcome of comparing a master with those of other nights."""

    level: float
    reference: float | None
    """None if there are too few nights to compare with."""
    nights: int
    scaled: bool = False
    """The reference is from longer darks, scaled down."""
    deviates: bool = False

    def __str__(self) -> str:
        if self.reference is None:
            return f"level {self.level:.1f} ADU, not checked ({self.nights} reference nights)"
        source = "scaled longer darks, " if self.scaled else ""
        verdict = "DEVIATES" if self.deviates else "ok"
        return (
            f"level {self.level:.1f} ADU, reference {self.reference:.1f} ADU ({source}{self.nights} nights): {verdict}"
        )


def compare_with_history(
    level: float,
    night: str,
    references: Sequence[HistoryReference],
    limit: float,
    exptime: float | None = None,
    min_nights: int = 3,
    max_nights: int = 10,
) -> HistoryResult:
    """Compares the level of a master with the median level of the nearest other nights.

    For a dark (exptime given) the references of the same exposure time are used. With too few of those, longer darks
    are scaled down to it, which is what the calibration does with them.

    Args:
        level: Median of the (bias subtracted, for a dark) master in ADU.
        night: Night of the master (YYYY-MM-DD), which is not used as reference.
        references: Masters of the same type, instrument and binning.
        limit: Allowed difference in ADU.
        exptime: Exposure time of a dark, None for a bias.
        min_nights: Nights needed to compare.
        max_nights: Number of nearest nights used.
    """
    others = [r for r in references if r.night != night and np.isfinite(r.level)]

    def distance(r: HistoryReference) -> int:
        return abs((date.fromisoformat(r.night) - date.fromisoformat(night)).days)

    def nearest(candidates: list[HistoryReference]) -> list[HistoryReference]:
        per_night: dict[str, HistoryReference] = {}
        for r in candidates:
            per_night[r.night] = r
        return sorted(per_night.values(), key=distance)[:max_nights]

    scaled = False
    if exptime is None:
        used = nearest(others)
    else:
        used = nearest([r for r in others if r.exptime is not None and exptimes_close(r.exptime, exptime)])
        longer = [r for r in others if r.exptime is not None and r.exptime > exptime]
        if len(used) < min_nights and longer:
            # the longest one of each night carries the dark current best
            longer.sort(key=lambda r: r.exptime or 0.0)
            candidates = [
                HistoryReference(r.night, r.level * exptime / r.exptime, exptime, r.reviewed)
                for r in longer
                if r.exptime
            ]
            if len(nearest(candidates)) >= min_nights:
                used, scaled = nearest(candidates), True

    if len(used) < min_nights:
        return HistoryResult(level, None, len(used))

    reference = float(np.median([r.level for r in used]))
    deviates = abs(level - reference) > limit
    # a master that a human has accepted also counts, so that a real change is flagged only until then
    reviewed = [r for r in used if r.reviewed]
    if deviates and reviewed and abs(level - reviewed[0].level) <= limit:
        deviates = False
    return HistoryResult(level, reference, len(used), scaled, deviates)


@dataclass
class FlatComparison:
    """Outcome of dividing a master flat by that of an earlier night, large scales removed."""

    change: float
    """Strongest change in percent within the circle that fits into the image, e.g. from dust."""
    x: int
    y: int
    """Position of that change in pixels of the master."""
    corner_change: float
    """Strongest change in percent in the corners, where the edge of the vignetting may move."""
    limit: float
    reference: str = ""

    @property
    def deviates(self) -> bool:
        return abs(self.change) > self.limit

    def __str__(self) -> str:
        verdict = "DEVIATES" if self.deviates else "ok"
        return (
            f"change {self.change:+.2f}% at ({self.x}, {self.y}), corners {self.corner_change:+.1f}%, "
            f"compared with {self.reference}: {verdict}"
        )


def _block_median(data: npt.NDArray[Any], block: int) -> npt.NDArray[Any]:
    """Median in blocks of the given size, incomplete blocks at the upper edges are cut off."""
    ny, nx = data.shape[0] // block, data.shape[1] // block
    blocks = data[: ny * block, : nx * block].reshape(ny, block, nx, block).swapaxes(1, 2)
    return np.asarray(np.median(blocks.reshape(ny, nx, -1), axis=2))


def compare_flats(flat: npt.NDArray[Any], reference: npt.NDArray[Any], limit: float, name: str = "") -> FlatComparison:
    """Searches for local changes, like new dust, between two flats of the same shape.

    Changes on scales of more than about an eighth of the image (e.g. gradients of the sky) are removed first.

    Args:
        flat: Data of the new flat.
        reference: Data of the flat to compare with.
        limit: Allowed change outside the corners in percent.
        name: Name of the reference.
    """
    if flat.shape != reference.shape:
        raise ValueError(f"Shapes of flats differ: {flat.shape} and {reference.shape}.")

    # ~512 blocks across are enough to resolve dust, and the median ignores hot and dead pixels
    block = max(1, min(flat.shape) // 512)
    new, old = _block_median(flat, block), _block_median(reference, block)
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = new / old
    good = np.isfinite(ratio) & (old > 0) & (new > 0)
    if not good.any():
        raise ValueError("Flats have no positive pixels in common.")
    ratio = np.where(good, ratio / np.median(ratio[good]), 1.0)

    # the large scales are smooth, so get them from a smaller image, which is much faster
    coarse = max(1, min(ratio.shape) // 128)
    small = _block_median(ratio, coarse)
    size = max(3, min(small.shape) // 8 | 1)
    background = median_filter(small, size=size, mode="nearest")
    large = np.ones_like(ratio)
    ny, nx = small.shape[0] * coarse, small.shape[1] * coarse
    large[:ny, :nx] = zoom(background, coarse, order=1, mode="nearest", grid_mode=True)
    large[ny:, :] = large[ny - 1, :]
    large[:, nx:] = large[:, nx - 1 : nx]
    change = 100.0 * gaussian_filter(ratio / large - 1.0, 2.0, mode="nearest")

    yy, xx = np.indices(change.shape)
    cy, cx = (change.shape[0] - 1) / 2, (change.shape[1] - 1) / 2
    inside = np.hypot(yy - cy, xx - cx) < 0.97 * min(change.shape) / 2
    iy, ix = np.unravel_index(int(np.argmax(np.where(inside, np.abs(change), -1.0))), change.shape)
    corners = change[~inside]
    return FlatComparison(
        change=float(change[iy, ix]),
        x=int((ix + 0.5) * block),
        y=int((iy + 0.5) * block),
        corner_change=float(corners[np.argmax(np.abs(corners))]),
        limit=limit,
        reference=name,
    )


__all__ = [
    "frame_level",
    "group_statistics",
    "group_outliers",
    "outside_limits",
    "HistoryReference",
    "HistoryResult",
    "compare_with_history",
    "FlatComparison",
    "compare_flats",
]
