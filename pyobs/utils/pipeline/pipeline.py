from __future__ import annotations

import asyncio
import logging
from functools import partial
from typing import Any

import astropy.units as u
import ccdproc
import numpy as np
import numpy.typing as npt
from astropy.stats import mad_std

from pyobs.images import Image, ImageProcessor
from pyobs.mixins.pipeline import PipelineMixin
from pyobs.object import Object
from pyobs.robotic.utils.archive import Archive
from pyobs.utils.enums import ImageType
from pyobs.utils.time import Time

log = logging.getLogger(__name__)


def _clip_deviation(data: npt.NDArray[Any], axis: int | None = None) -> npt.NDArray[Any]:
    """Deviation for clipping a stack of frames: scaled median absolute deviation, at least that of a typical pixel.

    With the standard deviation, an outlier can never be clipped in a small stack, since it raises the deviation itself:
    among N values, none is more than (N-1)/sqrt(N) sigma from the mean, i.e. 2.85 for 10 frames. The lower limit is for
    pixels in which most values happen to be the same (raw data are integers), which would lose all others.
    """
    deviation = np.asarray(mad_std(data, axis=axis, ignore_nan=True))
    return np.asarray(np.fmax(deviation, np.nanmedian(deviation)))


class Pipeline(Object, PipelineMixin):
    """Pipeline based on the astropy package ccdproc."""

    def __init__(
        self,
        steps: list[dict[str, Any] | ImageProcessor],
        archive: dict[str, Any] | Archive | None = None,
        **kwargs: Any,
    ):
        """Pipeline for science images.

        Args:
            steps: List of pipeline steps to perform.
            archive: Default archive config/object for steps that accept one (e.g.
                Calibration) and don't already specify their own. See
                PipelineMixin.__init__.
        """
        super().__init__(steps=steps, archive=archive, **kwargs)

    @staticmethod
    def _combine_calib_images(
        images: list[Image],
        bias: Image | None = None,
        normalize: bool = False,
        method: str = "average",
        keep_uncertainty: bool = False,
    ) -> Image:
        """Combine a list of given images.

        Args:
            images: List of images to combine.
            bias: If given, subtract from images before combining them.
            normalize: If True, images are normalized to median of 1 before and after combining them.
            method: Method for combining images.
            keep_uncertainty: If True, the master carries the standard error of the mean of the stack as uncertainty
                (ccdproc divides the std of the stack by sqrt(N)).
                Otherwise it has none: it is as large as the data itself, so a 4096x4096 master would no longer fit
                through the archive's upload limit.
        """

        # get bias
        bias_data = None if bias is None else bias.to_ccddata()

        # prepare images
        data = []
        for image in images:
            # trim and get CCDData object
            d = image.trim().to_ccddata()

            # subtract bias?
            if bias_data is not None:
                d = ccdproc.subtract_bias(d, bias_data)

            # normalize?
            if normalize:
                d = d.divide(np.median(d.data), handle_meta="first_found")

            # append
            data.append(d)

        # combine image
        combined = ccdproc.combine(
            data,
            method=method,
            sigma_clip=True,
            sigma_clip_low_thresh=5,
            sigma_clip_high_thresh=5,
            sigma_clip_func=np.nanmedian,
            sigma_clip_dev_func=_clip_deviation,
            mem_limit=2e9,
            unit="adu",
            combine_uncertainty_function=np.ma.std if keep_uncertainty else None,
        )

        # normalize?
        if normalize:
            combined = combined.divide(np.median(combined.data), handle_meta="first_found")

        # without keep_uncertainty, drop whatever uncertainty ccdproc produced (it is as large as the data itself)
        if not keep_uncertainty:
            combined.uncertainty = None

        # to Image and copy header
        image = Image.from_ccddata(combined)

        # add history
        for i, src in enumerate(images, 1):
            basename = src.header["FNAME"].replace(".fits.fz", "").replace(".fits", "")
            image.header[f"L1AVG{i:03d}"] = (basename, "Image used for average")
        image.header["RLEVEL"] = (1, "Reduction level")

        # finished
        return image

    async def _combine_calib_images_async(self, images: list[Image], **kwargs: Any) -> Image:
        return await asyncio.get_running_loop().run_in_executor(
            None, partial(self._combine_calib_images, images, **kwargs)
        )

    async def create_master_bias(self, images: list[Image], keep_uncertainty: bool = False) -> Image:
        """Create master bias frame.

        Args:
            images: List of raw bias frames.
            keep_uncertainty: Keep the standard error of the mean as uncertainty.

        Returns:
            Master bias frame.
        """
        return await self._combine_calib_images_async(images, keep_uncertainty=keep_uncertainty)

    async def create_master_dark(self, images: list[Image], bias: Image, keep_uncertainty: bool = False) -> Image:
        """Create master dark frame.

        Args:
            images: List of raw dark frames.
            bias: Bias frame to subtract from images.
            keep_uncertainty: Keep the standard error of the mean as uncertainty.

        Returns:
            Master dark frame.
        """
        return await self._combine_calib_images_async(images, bias=bias, keep_uncertainty=keep_uncertainty)

    async def create_master_flat(self, images: list[Image], bias: Image, keep_uncertainty: bool = False) -> Image:
        """Create master flat frame.

        Args:
            images: List of raw flat frames.
            bias: Bias frame to subtract from images.
            keep_uncertainty: Keep the standard error of the mean as uncertainty.

        Returns:
            Master flat frame.
        """
        return await self._combine_calib_images_async(
            images, bias=bias, normalize=True, method="median", keep_uncertainty=keep_uncertainty
        )

    async def calibrate(self, image: Image) -> Image:
        """Calibrate a single science frame.

        Args:
            image: Image to calibrate.

        Returns:
            Calibrated image.
        """

        # copy image
        calibrated = image.copy()

        # run pipeline
        image = await self.run_pipeline(calibrated)

        # set reduction level and return
        image.header["RLEVEL"] = (1, "Reduction level")
        return image

    @staticmethod
    async def find_master(
        archive: Archive,
        image_type: ImageType,
        time: Time,
        instrument: str,
        binning: str,
        filter_name: str | None = None,
        max_days: float | None = 30.0,
        exptime: float | None = None,
        exptime_tolerance: float = 0.01,
        exptime_max: float | None = None,
    ) -> Image | None:
        """Find and download master calibration frame.

        Args:
            archive: Image archive.
            image_type: Image type.
            time: Time to search at.
            instrument: Instrument to use.
            binning: Used binning.
            filter_name: Used filter.
            max_days: Maximum number of days from DATE-OBS to find frames.
            exptime: For DARK, prefer candidates close to this exposure time over ones merely
                close in DATE-OBS -- an exptime match within exptime_tolerance always sorts
                ahead of a non-matching one, regardless of how much closer in time the latter
                is. Ignored for other image types, and if no candidate has exptime set.
            exptime_tolerance: Relative tolerance used to rank exptime-closeness; see
                pyobs.utils.exptime_grouping.exptimes_close.
            exptime_max: For DARK, drop candidates whose exptime exceeds this (within
                exptime_tolerance) before ranking -- used to enforce "reference master scales
                down only" when exptime is a scale-down reference rather than an exact target.

        Returns:
            FrameInfo for master calibration frame or None.
        """

        # find reduced frames from +- N days
        log.info(
            "Searching for %s %s master calibration frames%s from instrument %s.",
            binning,
            image_type,
            "" if filter_name is None else " in " + filter_name,
            instrument,
        )
        infos = await archive.list_frames(
            start=None if max_days is None else time - max_days * u.day,
            end=None if max_days is None else time + max_days * u.day,
            instrument=instrument,
            image_type=image_type,
            binning=binning,
            filter_name=filter_name,
            rlevel=1,
        )

        # found none?
        if len(infos) == 0:
            log.warning("Could not find any matching %s calibration frames.", image_type)
            return None

        # scale-down-only reference lookup: drop candidates longer than exptime_max upfront
        if exptime_max is not None:
            ceiling = exptime_max * (1 + exptime_tolerance)
            infos = [i for i in infos if i.exptime is not None and i.exptime <= ceiling]
            if not infos:
                log.warning("Could not find any %s calibration frames with exptime <= %s.", image_type, exptime_max)
                return None

        # sort by diff to time, or -- for DARK with a target exptime -- by exptime-closeness
        # first so an exptime match always wins over a merely time-close non-match
        if exptime is not None and image_type == ImageType.DARK:
            s = sorted(
                infos,
                key=lambda i: (
                    float("inf") if i.exptime is None else abs(i.exptime - exptime),
                    abs((i.dateobs - time).sec),
                ),
            )
        else:
            s = sorted(infos, key=lambda i: abs((i.dateobs - time).sec))
        info = s[0]
        log.info("Found %s frame %s.", image_type.name, info.filename)

        # download it
        data = await archive.download_frames([info])
        return data[0]


__all__ = ["Pipeline"]
