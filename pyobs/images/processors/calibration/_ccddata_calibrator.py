from __future__ import annotations

import logging
from typing import Any, cast

import astropy.units as u
import numpy as np
import numpy.typing as npt
from astropy.nddata import CCDData, StdDevUncertainty

from pyobs.images import Image

log = logging.getLogger(__name__)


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
        self._ccd_data.uncertainty = StdDevUncertainty(self._calc_uncertainty())

        # error=False keeps the uncertainty set above, ccdproc only propagates it
        return ccdproc.ccd_process(
            self._ccd_data,
            error=False,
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

    def _calc_uncertainty(self) -> npt.NDArray[np.floating[Any]]:
        """Photon and read noise of the raw image in ADU.

        ccd_process(error=True) calculates it before subtracting the bias, i.e. takes the bias level for photons.
        The dark current must stay in, it has photon noise as well. Without a bias its level is unknown, so the raw
        values are used as they are.
        """
        # raw frames are usually uint16, which would overflow when multiplied with an integer gain
        gain, readnoise = float(self._image.header["DET-GAIN"]), float(self._image.header["DET-RON"])
        signal = self._image.data.astype(np.float64)
        if self._bias is not None:
            signal = signal - self._bias.data
        return cast(npt.NDArray[np.floating[Any]], np.sqrt(gain * np.maximum(signal, 0) + readnoise**2) / gain)

    def _warn_negative_values(self) -> None:
        """Warn about negative raw pixels, which a detector should not deliver."""
        negative = int(np.count_nonzero(self._image.data < 0))
        if negative > 0:
            log.warning("%d raw pixels are negative.", negative)
