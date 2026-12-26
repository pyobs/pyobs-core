"""Checks on the median level of raw calibration frames, run before they are combined into a master."""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np

from pyobs.images import Image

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


__all__ = ["frame_level", "group_statistics", "group_outliers", "outside_limits"]
