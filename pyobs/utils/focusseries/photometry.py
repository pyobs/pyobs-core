from __future__ import annotations

import logging
from typing import Any

import numpy as np

from pyobs.images import Image
from pyobs.images.processors.detection import SourceDetection
from pyobs.interfaces import AutoFocusPoint
from pyobs.object import get_object
from pyobs.utils.curvefit import fit_hyperbola
from pyobs.utils.focusseries.base import FocusSeries

log = logging.getLogger(__name__)


class PhotometryFocusSeries(FocusSeries):
    """Focus series based on source detection."""

    __module__ = "pyobs.utils.focusseries"

    def __init__(
        self,
        source_detection: SourceDetection,
        radius_column: str = "fluxrad50",
        min_fwhm: float | None = 3.0,
        max_ellipticity: float | None = 0.3,
        min_peak: float | None = None,
        min_sources: int = 3,
        **kwargs: Any,
    ):
        """Initialize a new photometry focus series.

        Uses the median radius of all sources that pass the filters below. Each filter needs its column in the
        catalog of the source detection, e.g. SepSourceDetection.

        Args:
            source_detection: Source detection to use for estimating PSF sizes.
            radius_column: Catalog column with the size of a source, e.g. "fluxrad50" or "fwhm".
            min_fwhm: Ignore sources with an FWHM below this [px], i.e. hot pixels and noise. None disables it.
            max_ellipticity: Ignore sources with a larger ellipticity. None disables it.
            min_peak: Ignore sources with a lower peak. None disables it.
            min_sources: Ignore images with fewer valid sources.
        """

        # stuff
        self._source_detection: SourceDetection = get_object(source_detection, SourceDetection)
        self._radius_col = radius_column
        self._min_fwhm = min_fwhm
        self._max_ellipticity = max_ellipticity
        self._min_peak = min_peak
        self._min_sources = min_sources
        self._data: list[dict[str, float]] = []

    def reset(self) -> None:
        """Reset focus series."""
        self._data = []

    async def analyse_image(self, image: Image, focus_value: float) -> None:
        """Analyse given image.

        Args:
            image: Image to analyse
            focus_value: Value to fit along, e.g. focus value or its offset
        """

        # do photometry
        image = await self._source_detection(image)
        sources = image.safe_catalog
        if sources is None:
            raise ValueError("No sources found.")

        # filter
        radius = np.asarray(sources[self._radius_col], dtype=float)
        valid = np.isfinite(radius) & (radius > 0)
        if self._min_fwhm is not None:
            valid &= np.asarray(sources["fwhm"], dtype=float) >= self._min_fwhm
        if self._max_ellipticity is not None:
            valid &= np.asarray(sources["ellipticity"], dtype=float) < self._max_ellipticity
        if self._min_peak is not None:
            valid &= np.asarray(sources["peak"], dtype=float) > self._min_peak
        radius = radius[valid]
        if len(radius) < self._min_sources:
            raise ValueError(f"Only {len(radius)} valid sources found, need at least {self._min_sources}.")

        # median radius, its error is the scatter between sources
        r = float(np.median(radius))
        rerr = float(np.std(radius))
        log.info("Found median %s of %.2f+-%.2f from %d sources.", self._radius_col, r, rerr, len(radius))

        # add to list
        self._data.append({"focus": focus_value, "r": r, "rerr": rerr})

    def get_data_points(self) -> list[AutoFocusPoint]:
        """Returns a list of data points."""
        return [AutoFocusPoint(focus=d["focus"], value=d["r"]) for d in self._data]

    def fit_focus(self) -> tuple[float, float]:
        """Fit focus from analysed images

        Returns:
            Tuple of new focus and its error
        """

        # get data
        data = [d for d in self._data if d["rerr"] > 0]
        if len(data) < 4:
            raise ValueError(f"Only {len(data)} valid images in focus series, need at least 4.")
        focus = [d["focus"] for d in data]
        r = [d["r"] for d in data]
        rerr = [d["rerr"] for d in data]

        # fit focus
        try:
            # fit_hyperbola returns (focus, variance), not (focus, error) -- take the
            # square root, otherwise the reported error is actually the variance and is
            # systematically too small (e.g. 0.01 mm true error would be reported as
            # 0.0001).
            foc, var = fit_hyperbola(focus, r, rerr)
            err = np.sqrt(var)
        except (RuntimeError, RuntimeWarning):
            raise ValueError("Could not find best focus.")

        # get min and max foci
        min_focus = np.min(focus)
        max_focus = np.max(focus)
        if foc < min_focus or foc > max_focus:
            raise ValueError(f"New focus out of bounds: {foc:.3f}+-{err:.3f}mm.")

        # return it
        return float(foc), float(err)


__all__ = ["PhotometryFocusSeries"]
