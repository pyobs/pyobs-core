from __future__ import annotations

import logging
from typing import Any, cast

import numpy as np
import numpy.typing as npt
from scipy import ndimage

from pyobs.images import Image
from pyobs.interfaces import AutoFocusPoint
from pyobs.utils.curvefit import fit_hyperbola
from pyobs.utils.focusseries.base import FocusSeries

log = logging.getLogger(__name__)


class ProjectionFocusSeries(FocusSeries):
    """Focus series from projected x/y."""

    __module__ = "pyobs.utils.focusseries"

    def __init__(
        self,
        backsub: bool = True,
        xbad: list[int] | None = None,
        ybad: list[int] | None = None,
        max_fwhm_ratio: float | None = 3.0,
        min_fwhm: float | None = 2.0,
        zero_lag_width: int = 1,
    ):
        """Initialize a new projection focus series.

        Args:
            backsub: Do background subtraction?
            xbad: Bad columns
            ybad: Bad rows
            max_fwhm_ratio: Ignore images whose FWHM in x or y is larger than this times the median of the series,
                e.g. from clouds or a failed fit. None disables it.
            min_fwhm: Ignore images whose FWHM in x or y is below this [px]. None disables it.
            zero_lag_width: If the FWHM of an axis is below min_fwhm, fit again without this many lags around zero
                lag. Pixel noise adds a narrow peak at zero lag, which the fit picks up in faint fields. 0 disables it.
        """

        # stuff
        self._backsub = backsub
        self._xbad = xbad
        self._ybad = ybad
        self._max_fwhm_ratio = max_fwhm_ratio
        self._min_fwhm = min_fwhm
        self._zero_lag_width = zero_lag_width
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

        # clean data
        if image.safe_data is None:
            return
        data = self._clean(image.data.astype(float), backsub=self._backsub, xbad=self._xbad, ybad=self._ybad)

        # get projections
        xproj = np.mean(data, axis=0)
        yproj = np.mean(data, axis=1)
        nx = len(xproj)
        ny = len(yproj)

        # remove background gradient
        xclean = xproj - ndimage.uniform_filter1d(xproj, nx // 10)
        yclean = yproj - ndimage.uniform_filter1d(yproj, ny // 10)

        # get window functions
        xwind = self._window_function(xclean, border=3)
        ywind = self._window_function(yclean, border=3)

        # calculate correlation functions
        xavg = np.average(xclean)
        yavg = np.average(yclean)
        x = xwind * (xclean - xavg) / xavg
        y = ywind * (yclean - yavg) / yavg
        xcorr = np.correlate(x, x, mode="same")
        ycorr = np.correlate(y, y, mode="same")

        # fit cc functions to get fwhm
        xfit = self._fit_axis(xcorr)
        yfit = self._fit_axis(ycorr)

        # log it
        log.info(
            "Found x=%.1f+-%.1f and y=%.1f+-%.1f.",
            xfit.params["fwhm"].value,
            xfit.params["fwhm"].stderr,
            yfit.params["fwhm"].value,
            yfit.params["fwhm"].stderr,
        )

        # add to list
        self._data.append(
            {
                "focus": focus_value,
                "x": float(xfit.params["fwhm"].value),
                "xerr": float(xfit.params["fwhm"].stderr),
                "y": float(yfit.params["fwhm"].value),
                "yerr": float(yfit.params["fwhm"].stderr),
            }
        )

    def get_data_points(self) -> list[AutoFocusPoint]:
        """Returns a list of data points."""
        return [AutoFocusPoint(focus=d["focus"], value=(d["x"] + d["y"]) / 2.0) for d in self._data]

    def fit_focus(self) -> tuple[float, float]:
        """Fit focus from analysed images

        Returns:
            Tuple of new focus and its error
        """

        # get data, ignoring failed and outlying measurements
        data = self._valid_data()
        if len(data) < 4:
            raise ValueError(f"Only {len(data)} valid images in focus series, need at least 4.")
        focus = [d["focus"] for d in data]
        xfwhm = [d["x"] for d in data]
        xsig = [d["xerr"] for d in data]
        yfwhm = [d["y"] for d in data]
        ysig = [d["yerr"] for d in data]

        # fit focus
        try:
            # fit_hyperbola returns (focus, variance) for each axis. The FWHM errors from the correlation fit are
            # much too small, so only use them as weights and scale the covariance to the scatter of the points.
            xfoc, xvar = fit_hyperbola(focus, xfwhm, xsig, absolute_sigma=False)
            yfoc, yvar = fit_hyperbola(focus, yfwhm, ysig, absolute_sigma=False)

            # inverse-variance weighted mean of the two axis estimates. They also differ systematically (e.g. from
            # astigmatism or seeing changing during the series), so add half their difference to the error.
            xweight = 1.0 / xvar
            yweight = 1.0 / yvar
            foc = (xfoc * xweight + yfoc * yweight) / (xweight + yweight)
            err = np.sqrt(1.0 / (xweight + yweight) + ((xfoc - yfoc) / 2.0) ** 2)
        except (RuntimeError, RuntimeWarning, ZeroDivisionError):
            raise ValueError("Could not find best focus.")
        if not np.isfinite(foc) or not np.isfinite(err):
            raise ValueError("Could not find best focus.")

        # get min and max foci
        min_focus = np.min(focus)
        max_focus = np.max(focus)
        if foc < min_focus or foc > max_focus:
            raise ValueError(f"New focus out of bounds: {foc:.3f}+-{err:.3f}mm.")

        # return it
        return float(foc), float(err)

    def _valid_data(self) -> list[dict[str, float]]:
        """Measurements with finite values and positive errors, without outliers in FWHM."""
        data = [
            d
            for d in self._data
            if all(np.isfinite(d[k]) for k in ("focus", "x", "xerr", "y", "yerr")) and d["xerr"] > 0 and d["yerr"] > 0
        ]
        if self._min_fwhm is not None:
            data_min = [d for d in data if d["x"] >= self._min_fwhm and d["y"] >= self._min_fwhm]
        else:
            data_min = data
        if self._max_fwhm_ratio is None or len(data_min) == 0:
            valid = data_min
        else:
            xmax = self._max_fwhm_ratio * np.median([d["x"] for d in data_min])
            ymax = self._max_fwhm_ratio * np.median([d["y"] for d in data_min])
            valid = [d for d in data_min if d["x"] <= xmax and d["y"] <= ymax]
        for d in data:
            if d not in valid:
                log.warning("Ignoring image at focus %.3f with FWHM x=%.1f, y=%.1f.", d["focus"], d["x"], d["y"])
        return valid

    def _fit_axis(self, correl: npt.NDArray[np.floating[Any]]) -> Any:
        """Fits the correlation, again without the zero lag if the result is just the noise peak."""
        fit = self._fit_correlation(correl)
        if self._min_fwhm is None or self._zero_lag_width <= 0 or fit.params["fwhm"].value >= self._min_fwhm:
            return fit
        log.info("FWHM of %.1f is probably the noise peak, fitting without zero lag.", fit.params["fwhm"].value)
        return self._fit_correlation(correl, self._zero_lag_width)

    @staticmethod
    def _window_function(arr: npt.NDArray[np.floating[Any]], border: int = 0) -> npt.NDArray[np.floating[Any]]:
        """
        Creates a sine window function of the same size as some 1-D array "arr".
        Optionally, a zero border at the edges is added by "scrunching" the window.
        """
        ndata = len(arr)
        nwind = ndata - 2 * border
        w = np.zeros(ndata)
        for i in range(nwind):
            w[i + border] = np.sin(np.pi * (i + 1.0) / (nwind + 1.0))
        return w

    @staticmethod
    def _clean(
        data: npt.NDArray[np.floating[Any]],
        backsub: bool = True,
        xbad: list[int] | None = None,
        ybad: list[int] | None = None,
    ) -> npt.NDArray[np.floating[Any]]:
        """
        Removes global slopes and fills up bad rows (ybad) or columns (xbad).
        """
        ny, nx = data.shape

        # REMOVE BAD COLUMNS AND ROWS
        if xbad is not None:
            for xb in xbad:
                x1 = xb - 1
                if x1 < 0:
                    x1 = 1
                x2 = x1 + 2
                if x2 >= nx:
                    x2 = nx - 1
                    x1 = x2 - 2
                for j in range(ny):
                    data[j][xb] = 0.5 * (data[j][x1] + data[j][x2])
        if ybad is not None:
            for yb in ybad:
                y1 = yb - 1
                if y1 < 0:
                    y1 = 1
                y2 = y1 + 2
                if y2 >= ny:
                    y2 = ny - 1
                    y1 = y2 - 2
                for i in range(nx):
                    data[yb][i] = 0.5 * (data[y1][i] + data[y2][i])

        # REMOVE GLOBAL SLOPES
        if backsub:
            xsl = np.median(data, axis=0)
            ysl = np.median(data, axis=1).reshape((ny, 1))
            xsl -= np.mean(xsl)
            ysl -= np.mean(ysl)
            xslope = np.tile(xsl, (ny, 1))
            yslope = np.tile(ysl, (1, nx))
            return cast(npt.NDArray[np.floating[Any]], data - xslope - yslope)
        else:
            return data

    @staticmethod
    def _fit_correlation(correl: npt.NDArray[np.floating[Any]], zero_lag_width: int = 0) -> Any:
        from lmfit.models import GaussianModel

        # create Gaussian model
        model = GaussianModel()

        # ignore lags around zero lag (np.correlate with mode="same" puts it at len // 2)
        x = np.arange(len(correl))
        keep = np.abs(x - len(correl) // 2) > zero_lag_width if zero_lag_width > 0 else np.ones(len(x), dtype=bool)

        # initial guess
        pars = model.guess(correl[keep], x=x[keep])
        pars["sigma"].value = 20.0

        # fit
        return model.fit(correl[keep], pars, x=x[keep])


__all__ = ["ProjectionFocusSeries"]
