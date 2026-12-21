from __future__ import annotations

import asyncio
import logging
from typing import Any

import astropy.units as u
import numpy as np
import numpy.typing as npt
from astropy.coordinates import AltAz, SkyCoord
from astropy.wcs import WCS
from astropy.wcs.utils import proj_plane_pixel_scales
from scipy.optimize import least_squares

from pyobs.events import Event, NewImageEvent
from pyobs.images import Image, ImageProcessor
from pyobs.mixins.pipeline import PipelineMixin
from pyobs.modules import Module
from pyobs.utils.enums import ImageType
from pyobs.utils.publisher import Publisher
from pyobs.utils.time import Time

log = logging.getLogger(__name__)


def _moffat(p: npt.NDArray[Any], x: npt.NDArray[Any], y: npt.NDArray[Any]) -> npt.NDArray[Any]:
    """Elliptical Moffat profile with parameters (amplitude, x0, y0, alpha_a, alpha_b, theta, beta, background)."""
    amplitude, x0, y0, alpha_a, alpha_b, theta, beta, background = p
    cos, sin = np.cos(theta), np.sin(theta)
    u_ = cos * (x - x0) + sin * (y - y0)
    v = -sin * (x - x0) + cos * (y - y0)
    return np.asarray(background + amplitude * (1.0 + (u_ / alpha_a) ** 2 + (v / alpha_b) ** 2) ** (-beta))


def _fit_star(data: npt.NDArray[Any], x: float, y: float, radius: int) -> tuple[float, float, float] | None:
    """Fit a Moffat profile to the star at the given (0-based) position.

    Returns:
        FWHM (geometric mean of both axes) in pixels, ellipticity and angle of the long axis in radians, or None, if
        the star is too close to the edge or the fit fails.
    """
    xi, yi = int(round(x)), int(round(y))
    if not (radius <= xi < data.shape[1] - radius and radius <= yi < data.shape[0] - radius):
        return None
    stamp = data[yi - radius : yi + radius + 1, xi - radius : xi + radius + 1].astype(float)

    # background level and noise from the border of the stamp
    border = np.concatenate([stamp[0], stamp[-1], stamp[1:-1, 0], stamp[1:-1, -1]])
    background = float(np.median(border))
    noise = max(1.4826 * float(np.median(np.abs(border - background))), 1.0)
    amplitude = float(stamp[radius, radius]) - background
    if amplitude <= 0:
        return None

    yy, xx = np.mgrid[-radius : radius + 1, -radius : radius + 1]
    max_alpha = 2.0 * radius
    fit = least_squares(
        lambda p: (_moffat(p, xx, yy) - stamp).ravel(),
        [amplitude, 0.0, 0.0, 3.0, 3.0, 0.0, 3.0, background],
        bounds=(
            [0.0, -3.0, -3.0, 0.5, 0.5, -4.0, 1.2, -np.inf],
            [np.inf, 3.0, 3.0, max_alpha, max_alpha, 4.0, 10.0, np.inf],
        ),
        loss="soft_l1",
        f_scale=noise,
    )
    alpha_a, alpha_b, theta, beta = fit.x[3:7]
    if not fit.success or max(alpha_a, alpha_b) > 0.99 * max_alpha:
        return None

    fwhm_a, fwhm_b = (2.0 * alpha * np.sqrt(2.0 ** (1.0 / beta) - 1.0) for alpha in (alpha_a, alpha_b))
    if alpha_b > alpha_a:
        theta += np.pi / 2.0
    return (
        float(np.sqrt(fwhm_a * fwhm_b)),
        float(1.0 - min(fwhm_a, fwhm_b) / max(fwhm_a, fwhm_b)),
        float(theta),
    )


class Seeing(Module, PipelineMixin):
    """Measures the image quality (FWHM and elongation of stars) on new images.

    The result is the delivered image quality, i.e. atmosphere, telescope and tracking together. Only object frames
    are used. Elliptical Moffat profiles are fitted to the brightest stars of the source catalog that are neither
    saturated, flagged nor too elongated. Per image, the following values are published:

    - ``time``: DATE-OBS of the image.
    - ``fwhm``: median FWHM of the fitted profiles in arcsec.
    - ``fwhm_zenith``: ``fwhm / airmass**0.6``.
    - ``seeing``: same as ``fwhm_zenith``, under the name that pyobs-weather's ``Seeing`` sensor reads.
    - ``hfd``: median half-flux diameter from the catalog in arcsec.
    - ``ellipticity``: median ellipticity of the fitted profiles.
    - ``elongation_angle``: direction of the long axis relative to the vertical in degrees, in (-90, 90]. Positive
      angles go from the zenith direction towards east.
    - ``n_stars``: number of stars used.
    - ``airmass``, ``filter``, ``exptime``, ``focus``: taken from the header.

    Values that can't be determined are None.
    """

    __module__ = "pyobs.modules.image"

    def __init__(
        self,
        sources: str | list[str] | None = None,
        publisher: Publisher | dict[str, Any] | None = None,
        pipeline: list[dict[str, Any] | ImageProcessor] | None = None,
        max_ellipticity: float = 0.2,
        min_stars: int = 5,
        saturation_fraction: float = 0.7,
        max_stars: int = 100,
        **kwargs: Any,
    ):
        """Creates a new seeing estimator.

        Args:
            sources: List of sources (e.g. cameras) to process images from or None for all.
            publisher: Publisher to publish results to.
            pipeline: Steps to run on the image before measuring, usually a source detection. Without it, the image
                must already contain a catalog.
            max_ellipticity: Maximum ellipticity for sources to consider.
            min_stars: Minimum number of stars for a result.
            saturation_fraction: Ignore stars with a peak above this fraction of the saturation level.
            max_stars: Maximum number of stars to fit, brightest first.
        """
        Module.__init__(self, **kwargs)
        PipelineMixin.__init__(self, pipeline)

        # stuff
        self._sources = [sources] if isinstance(sources, str) else sources
        self._publisher = None if publisher is None else self.add_child_object(publisher, Publisher)
        self._max_ellipticity = max_ellipticity
        self._min_stars = min_stars
        self._saturation_fraction = saturation_fraction
        self._max_stars = max_stars

        # images waiting for processing
        self._queue: asyncio.Queue[str] = asyncio.Queue(maxsize=5)
        self.add_background_task(self._worker, restart=True)

    async def open(self) -> None:
        """Open module."""
        await Module.open(self)

        # subscribe to channel with new images
        log.info("Subscribing to new image events...")
        await self.comm.register_event(NewImageEvent, self.process_new_image_event)

    async def process_new_image_event(self, event: Event, sender: str) -> bool:
        """Queues a new image for measurement.

        Args:
            event:  New image event
            sender: Who sent the event?

        Returns:
            Whether the image has been queued.
        """
        if not isinstance(event, NewImageEvent):
            return False

        # filter by source and image type
        if self._sources is not None and sender not in self._sources:
            return False
        if event.image_type is not None and event.image_type != ImageType.OBJECT:
            return False

        # put into queue, drop the oldest image, if we can't keep up
        if self._queue.full():
            log.warning("Too many images waiting, skipping %s.", self._queue.get_nowait())
        self._queue.put_nowait(event.filename)
        return True

    async def _worker(self) -> None:
        while True:
            filename = await self._queue.get()
            try:
                await self.process_image(filename)
            except Exception:
                log.exception("Could not measure image %s.", filename)

    async def process_image(self, filename: str) -> bool:
        """Measures a single image and publishes the result.

        Args:
            filename: Image to measure.

        Returns:
            Whether a result has been published.
        """
        log.info("Downloading file %s...", filename)
        try:
            image = await self.vfs.read_image(filename)
        except FileNotFoundError:
            log.error("Could not download image.")
            return False

        result = await asyncio.to_thread(self._measure, await self.run_pipeline(image))
        if result is None:
            return False

        log.info(
            "FWHM=%.2f arcsec, ellipticity=%.2f from %d stars.",
            result["fwhm"],
            result["ellipticity"],
            result["n_stars"],
        )
        if self._publisher is not None:
            await self._publisher(**result)
        return True

    def _measure(self, image: Image) -> dict[str, Any] | None:
        header = image.header
        catalog = image.safe_catalog
        if catalog is None:
            log.warning("Image contains no source catalog.")
            return None

        # select stars
        mask = catalog["ellipticity"] < self._max_ellipticity
        if "flag" in catalog.colnames:
            mask &= catalog["flag"] == 0
        saturation = self._saturation(image)
        if saturation is not None and "peak" in catalog.colnames:
            mask &= catalog["peak"] < self._saturation_fraction * saturation
        stars = catalog[mask]
        if "flux" in stars.colnames:
            stars = stars[np.argsort(np.asarray(stars["flux"]))[::-1]]

        wcs = WCS(header)
        if not wcs.has_celestial:
            log.warning("Image has no celestial WCS, can't determine pixel scale.")
            return None
        pixel_scale = float(np.mean(proj_plane_pixel_scales(wcs.celestial))) * 3600.0

        # fit the brightest stars, catalog positions are 1-based
        fits, used = [], []
        for i, star in enumerate(stars):
            radius = 12
            if "fluxrad50" in stars.colnames:
                radius = int(np.clip(4.0 * star["fluxrad50"], 12, 30))
            fit = _fit_star(image.data, star["x"] - 1.0, star["y"] - 1.0, radius)
            if fit is not None:
                fits.append(fit)
                used.append(i)
                if len(fits) >= self._max_stars:
                    break
        if len(fits) < self._min_stars:
            log.info("Only %d usable stars in image, skipping.", len(fits))
            return None
        fwhms, ellipticities, angles = np.array(fits).T
        fwhm = float(np.median(fwhms)) * pixel_scale

        # half-flux diameter, which depends much less on the detection threshold than the FWHM from moments
        hfd = None
        if "fluxrad50" in stars.colnames:
            hfd = 2.0 * float(np.median(stars["fluxrad50"][used])) * pixel_scale

        airmass = header.get("AIRMASS")
        fwhm_zenith = None if airmass is None else fwhm / airmass**0.6
        return {
            "time": header["DATE-OBS"] if "DATE-OBS" in header else Time.now().isot,
            "fwhm": fwhm,
            "hfd": hfd,
            "fwhm_zenith": fwhm_zenith,
            "seeing": fwhm_zenith,
            "ellipticity": float(np.median(ellipticities)),
            "elongation_angle": self._elongation_angle(image, wcs.celestial, ellipticities, angles),
            "n_stars": len(fits),
            "airmass": airmass,
            "filter": header.get("FILTER"),
            "exptime": header.get("EXPTIME"),
            "focus": header.get("TEL-FOCU"),
        }

    @staticmethod
    def _saturation(image: Image) -> float | None:
        """Saturation level in ADU, or None if unknown."""
        levels = []
        if "DATAMAX" in image.header:
            levels.append(float(image.header["DATAMAX"]))
        if "DET-SATU" in image.header and image.header.get("DET-GAIN"):
            levels.append(float(image.header["DET-SATU"]) / float(image.header["DET-GAIN"]))
        return min(levels) if levels else None

    def _elongation_angle(
        self, image: Image, wcs: WCS, ellipticities: npt.NDArray[Any], angles: npt.NDArray[Any]
    ) -> float | None:
        """Mean direction of the long axis of the stars relative to the vertical."""
        if "DATE-OBS" not in image.header:
            return None
        try:
            location = self.location
        except AttributeError:
            return None

        # mean direction in pixel coordinates, weighted by ellipticity (angles are only defined modulo 180 deg)
        theta = np.angle(np.sum(ellipticities * np.exp(2j * angles))) / 2.0

        # position angle of that direction on sky
        height, width = image.data.shape[-2:]
        x, y = width / 2.0, height / 2.0
        center = wcs.pixel_to_world(x, y)
        offset = wcs.pixel_to_world(x + 100.0 * np.cos(theta), y + 100.0 * np.sin(theta))

        # position angle of the zenith
        obstime = Time(image.header["DATE-OBS"])
        zenith = SkyCoord(alt=90 * u.deg, az=0 * u.deg, frame=AltAz(obstime=obstime, location=location))

        angle = center.position_angle(offset) - center.position_angle(zenith.transform_to(center.frame))
        return float(90.0 - (90.0 - angle.deg) % 180.0)


__all__ = ["Seeing"]
