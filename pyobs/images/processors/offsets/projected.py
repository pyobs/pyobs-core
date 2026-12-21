import logging
from typing import Any, cast

import numpy as np
import numpy.typing as npt
from scipy import ndimage
from scipy.interpolate import UnivariateSpline
from scipy.optimize import fmin

from pyobs.images import Image
from pyobs.images.meta import PixelOffsets
from pyobs.utils.fits import fitssec

from .offsets import Offsets

log = logging.getLogger(__name__)


class ProjectedOffsets(Offsets):
    """
    Compute pixel offsets for guiding by correlating 1D projections of the current image with a reference frame.

    This processor implements an auto-guiding method based on collapsing
    images along the x and y axes and cross-correlating these 1D profiles against a
    stored reference. On the first invocation, it initializes by storing the reference
    projections from the input image and returns. On subsequent calls, it computes the
    current projections, performs background (sky) subtraction, estimates sub-pixel
    shifts via cross-correlation and Gaussian peak fitting, and stores the resulting
    PixelOffsets(dx, dy) in the image metadata. Pixel data and FITS headers are not
    modified.

    :param background_2d: Remove the sky in 2D and only correlate significant pixels. Off by default.
    :param kwargs: Additional keyword arguments forwarded to
                   :class:`pyobs.images.processors.offsets.Offsets`.

    Projected Offsets behavior
    --------------------------
    - Reference initialization:

      - If no reference is set, processes the input image to obtain sky-subtracted
        1D projections along x and y, stores them as the reference, and returns.

    - Per-image guiding update:

      - Processes the current image to obtain sky-subtracted 1D projections.
      - Computes dx and dy by cross-correlating current vs. reference projections
        and fitting a Gaussian to the correlation peak within a small window to obtain
        sub-pixel offsets.
      - If either axis fails to produce a valid offset, logs a warning and returns
        the image unchanged.
      - Otherwise, attaches PixelOffsets(dx, dy) to image metadata.

    - Cropping via TRIMSEC:

      - If the FITS header contains TRIMSEC in the form "[x0:x1,y0:y1]" (1-based, inclusive),
        the image is cropped to that rectangle before projection.

    - Projection and sky subtraction:

      - Collapses the image by summing rows and columns with NaN-safe summation.
      - Subtracts a smooth sky continuum from each 1D projection:

        - Divides the projection into sbin=10 bins.
        - For each bin, estimates the continuum level as the median of the upper
          fraction (frac=0.15) of values.
        - Fits a spline (UnivariateSpline) through these bin medians and subtracts
          the fitted continuum from the projection.

    - With background_2d=True, this is used instead, for bright or structured skies (e.g. twilight):

      - Estimates a smooth 2D background with a median filter (32 px boxes, on every 2nd pixel) and subtracts it.
      - Sets all pixels below 5 sigma of the noise to zero, so that only stars remain.
      - Collapses the image by summing rows and columns.

    Projected Offsets input/output
    ------------------------------
    - Input: :class:`pyobs.images.Image` with 2D pixel data; optional TRIMSEC header
      for cropping prior to projection.
    - Output: :class:`pyobs.images.Image` with PixelOffsets(dx, dy) set in metadata
      after the reference is initialized; otherwise unchanged.

    Projected Offsets configuration (YAML)
    --------------------------------------
    Initialize on first frame, then report offsets on subsequent frames:

    .. code-block:: yaml

       class: pyobs.images.processors.offsets.ProjectedOffsets
       background_2d: false

    Notes
    -----
    - Offset sign convention: positive dx indicates that the current image’s x-profile
      is shifted to larger pixel indices relative to the reference; similarly for dy.
      Ensure this matches the downstream module that applies the offsets.
    - The Gaussian fit is performed around the cross-correlation peak within a window
      of width fit_width=10 by default; failed fits or peaks outside the window result
      in no offset update.
    - The parameters of both sky subtractions are fixed in this implementation.
    - Call reset() to clear the stored reference projections and reinitialize on the
      next image.
    """

    __module__ = "pyobs.images.processors.offsets"

    def __init__(self, background_2d: bool = False, **kwargs: Any):
        """Initializes a new auto guiding system."""
        Offsets.__init__(self, **kwargs)
        self._background_2d = background_2d

        # init
        self._ref_image: tuple[npt.NDArray[np.floating[Any]], npt.NDArray[np.floating[Any]]] | None = None

    async def reset(self) -> None:
        """Resets guiding."""
        log.info("Reset auto-guiding.")
        self._ref_image = None

    async def __call__(self, image: Image) -> Image:
        """Processes an image and sets x/y pixel offset to reference in offset attribute.

        Args:
            image: Image to process.

        Returns:
            Original image.

        Raises:
            ValueError: If offset could not be found.
        """

        if not self._reference_initialized():
            log.info("Initialising auto-guiding with new image...")
            self._ref_image = self._process(image)
            return image

        log.info("Perform auto-guiding on new image...")
        sum_x, sum_y = self._process(image)

        if self._ref_image is None:
            raise ValueError("No reference image.")
        dx = self._calc_1d_offset(sum_x, self._ref_image[0])
        dy = self._calc_1d_offset(sum_y, self._ref_image[1])
        if dx is None or dy is None:
            log.warning("Could not correlate peaks.")
            return image

        image.set_meta(PixelOffsets(dx, dy))
        return image

    def _reference_initialized(self) -> bool:
        return self._ref_image is not None

    def _process(
        self,
        image: Image,
    ) -> tuple[npt.NDArray[np.floating[Any]], npt.NDArray[np.floating[Any]]]:
        """Project image along x and y axes and return results.

        Args:
            image: Image to process.

        Returns:
            Projected images.
        """

        # trim to trimsec, if set
        data = fitssec(image)

        # remove sky and noise in 2D, then collapse
        if self._background_2d:
            stars = self._remove_background(data)
            return np.sum(stars, 0), np.sum(stars, 1)

        # collapse
        sum_x = np.nansum(data, 0)
        sum_y = np.nansum(data, 1)

        # sky subtraction
        return self._subtract_sky(sum_x), self._subtract_sky(sum_y)

    @staticmethod
    def _subtract_sky(
        data: npt.NDArray[np.floating[Any]], frac: float = 0.15, sbin: int = 10
    ) -> npt.NDArray[np.floating[Any]]:
        # find continuum for every of the sbin bins
        bins = np.zeros((sbin,))
        binxs = np.zeros((sbin,))
        x = list(range(len(data)))
        w1 = 0.0
        w2 = float(len(x)) / sbin
        for i in range(sbin):
            # sort data in range
            bindata = list(reversed(sorted(data[int(w1) : int(w2)].tolist())))
            # calculate median and set wavelength
            bins[i] = np.median(bindata[int(-frac * len(bindata)) : -1])
            binxs[i] = np.mean(x[int(w1) : int(w2)])
            # reset ranges
            w1 = w2
            w2 += float(len(x)) / sbin
            # check for last bin
            if i == sbin - 1:
                w2 = len(x)

        # fit it
        w = np.where(~np.isnan(bins))
        ip = UnivariateSpline(binxs[w], bins[w])
        cont = ip(x)

        # return continuum
        return cast(npt.NDArray[np.floating[Any]], data - cont)

    @staticmethod
    def _remove_background(
        data: npt.NDArray[np.floating[Any]], box_size: int = 32, step: int = 2, threshold: float = 5.0
    ) -> npt.NDArray[np.floating[Any]]:
        """
        Remove the sky background and keep only pixels significantly above the noise.

        A bright or structured sky (twilight, vignetting, steps between amplifiers) is fixed to the detector,
        so anything left of it pulls the correlation towards a wrong shift.

        Args:
            data: 2D image data.
            box_size: Size of the median box for the background in pixels.
            step: Only every step-th pixel is used for the background, for speed.
            threshold: Keep pixels above this many sigmas of the noise.

        Returns:
            Background subtracted image with all pixels below the threshold set to zero.
        """

        # replace NaNs, so that they don't spread
        finite = np.isfinite(data)
        if not finite.all():
            data = np.where(finite, data, np.median(data[finite]))

        # smooth background from a median filter on a sub-sampled image, scaled up to full size again
        small = data[::step, ::step]
        # filtering rows and columns one after the other is much faster than a 2D median filter
        size = max(box_size // step, 1)
        background = ndimage.median_filter(ndimage.median_filter(small, size=(1, size)), size=(size, 1))
        # pixel i of the full image is at i/step in the sub-sampled one, any offset leaves residuals at edges
        background = ndimage.affine_transform(
            background, (1 / step, 1 / step), output_shape=data.shape, order=1, mode="nearest"
        )

        # subtract it and clip the noise, estimated from the median absolute deviation
        residual = data - background
        sample = residual[::step, ::step]
        sigma = 1.4826 * np.median(np.abs(sample - np.median(sample)))
        return np.where(residual > threshold * sigma, residual, 0.0)

    @staticmethod
    def _calc_1d_offset(
        data1: npt.NDArray[np.floating[Any]], data2: npt.NDArray[np.floating[Any]], fit_width: int = 10
    ) -> float | None:
        # do cross-correlation
        corr = np.correlate(data1, data2, "full")

        # find index of maximum
        i_max = np.argmax(corr)
        if corr[i_max] <= 0:
            # no signal in at least one of the two profiles, e.g. no stars due to clouds
            return None
        centre = i_max - data1.size + 1

        # cut window
        x = np.linspace(centre - fit_width, centre + fit_width, 2 * fit_width + 1)
        y = corr[i_max - fit_width : i_max + fit_width + 1]

        # moment calculation for initial guesses
        total = float(y.sum())
        mean = (x * y).sum() / total
        variance = (x * x * y).sum() / total - mean**2

        # initial guess
        guesses = [np.max(y), mean, variance]

        # perform fit
        result = fmin(ProjectedOffsets._gaussian_fit, guesses, args=(y, x), disp=False)

        # sanity check and finish up
        shift = float(result[1])
        if shift < centre - fit_width or shift > centre + fit_width:
            return None
        return shift

    @staticmethod
    def _gaussian_fit(pars: list[float], y: npt.NDArray[np.floating[Any]], x: npt.NDArray[np.floating[Any]]) -> float:
        err = y - ProjectedOffsets._gaussian(pars, x)
        return float((err * err).sum())

    @staticmethod
    def _gaussian(pars: list[float], x: npt.NDArray[np.floating[Any]]) -> npt.NDArray[np.floating[Any]]:
        a = pars[0]
        x0 = pars[1]
        sigma = pars[2]
        return cast(npt.NDArray[np.floating[Any]], a * np.exp(-((x - x0) ** 2) / (2.0 * sigma**2)))


__all__ = ["ProjectedOffsets"]
