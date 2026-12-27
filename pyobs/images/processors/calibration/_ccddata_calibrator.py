from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager

import astropy.units as u
import numpy as np
from astropy.nddata import CCDData

from pyobs.images import Image

log = logging.getLogger(__name__)


def _is_not_negative_values_message(record: logging.LogRecord) -> bool:
    return not (record.funcName == "create_deviation" and record.getMessage().startswith("Negative values in array"))


@contextmanager
def _without_negative_values_message() -> Iterator[None]:
    """Drop ccdproc's "Negative values in array will be replaced with nan".

    ccdproc.create_deviation() logs it as a warning for every frame, without checking whether there are
    any negative values. It uses the root logger directly, so the filter has to go there.
    """
    root = logging.getLogger()
    root.addFilter(_is_not_negative_values_message)
    try:
        yield
    finally:
        root.removeFilter(_is_not_negative_values_message)


class _CCDDataCalibrator:
    def __init__(
        self,
        image: Image,
        bias: Image | None = None,
        dark: Image | None = None,
        flat: Image | None = None,
        dark_scale: bool = True,
    ):
        # to_ccddata() below never carries a catalog through anyway, so drop it before trim() to
        # avoid its stale-catalog guard rejecting an image whose catalog wouldn't survive regardless.
        if image.safe_catalog is not None:
            image = image.copy()
            image.catalog = None
        self._image = image.trim()
        self._bias = self._optional_to_ccddata(bias)
        self._dark = self._optional_to_ccddata(dark)
        self._flat = self._optional_to_ccddata(flat)
        # whether ccd_process() should rescale the dark to the science exptime -- False for an
        # exact exptime-match master, which is used as-is (see Calibration._find_dark_master).
        self._dark_scale = dark_scale

        self._ccd_data = self._image.to_ccddata()

        # ccdproc.subtract_dark() requires dark_exposure/data_exposure to be Quantity objects
        # whenever a dark frame is given, even when dark_scale=False -- scale only controls
        # whether their values are *used* to compute a scale factor, not whether they're
        # required. A legacy master with no EXPTIME at all (see Reduction._create_master_darks'
        # fallback, only reachable with dark_scale=False) has no real value to give it, so fall
        # back to a placeholder there -- it's never read since scale=False skips the division.
        if dark is not None:
            self._dark_exp_time = dark.header["EXPTIME"] if "EXPTIME" in dark.header else 1.0

    @staticmethod
    def _optional_to_ccddata(image: Image | None) -> CCDData | None:
        if image is None:
            return None
        return image.to_ccddata()

    def __call__(self) -> Image:
        calibrated_ccd_data = self._calibrate_image()

        calibrated = Image.from_ccddata(calibrated_ccd_data)
        return calibrated

    def _calibrate_image(self) -> CCDData:
        import ccdproc

        self._warn_negative_values()
        with _without_negative_values_message():
            return ccdproc.ccd_process(
                self._ccd_data,
                error=True,
                master_bias=self._bias,
                dark_frame=self._dark,
                master_flat=self._flat,
                bad_pixel_mask=None,
                gain=self._image.header["DET-GAIN"] * u.electron / u.adu,
                readnoise=self._image.header["DET-RON"] * u.electron,
                dark_exposure=self._dark_exp_time * u.second if self._dark is not None else None,
                data_exposure=self._image.header["EXPTIME"] * u.second,
                dark_scale=self._dark_scale,
                gain_corrected=False,
            )

    def _warn_negative_values(self) -> None:
        """Warn about negative raw pixels: ccdproc sets their uncertainty (not their data) to NaN."""
        data = self._image.safe_data
        negative = 0 if data is None else int(np.count_nonzero(data < 0))
        if negative > 0:
            log.warning("%d raw pixels are negative, their uncertainty is NaN.", negative)
