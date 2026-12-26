from __future__ import annotations

import asyncio
import logging
import math
import os
import os.path
import statistics
from typing import Any

import astropy.units as u
import numpy as np

from pyobs.images import Image
from pyobs.images.meta import CalibrationFailed
from pyobs.object import get_object
from pyobs.robotic.utils.archive import Archive, FrameInfo
from pyobs.utils.enums import ImageType
from pyobs.utils.exceptions import ArchiveError
from pyobs.utils.exptime_grouping import group_by_exptime
from pyobs.utils.fits import FilenameFormatter
from pyobs.utils.time import Time

from .frame_checks import (
    FlatComparison,
    HistoryReference,
    HistoryResult,
    compare_flats,
    compare_with_history,
    frame_level,
    group_outliers,
    group_statistics,
    outside_limits,
)
from .pipeline import Pipeline
from .progress import MasterCalibCreated, ProgressCallback, RawFrameRejected, ScienceFrameProcessed
from .reduction_base import ReductionBase, ReductionResult

log = logging.getLogger(__name__)


# Only darks carry their exposure time: there is one master per exposure time (see #832), while the exposure time of a
# master bias or flat is that of its first raw frame and would change the name when that frame is left out.
FILENAME = (
    "{SITEID}{TELID}-{INSTRUME}-{DAY-OBS|date:}-{IMAGETYP}{EXPTIME|darktime}-{XBINNING}x{YBINNING}{FILTER|filter}.fits"
)


class Reduction(ReductionBase):
    def __init__(
        self,
        archive: dict[str, Any] | Archive,
        pipeline: dict[str, Any] | Pipeline,
        filenames_calib: str = FILENAME,
        min_flats: int = 10,
        output: str | dict[str, Any] | Archive | None = None,
        create_calibs: bool = True,
        calib_science: bool = True,
        progress_callback: ProgressCallback | None = None,
        dark_exptime_tolerance: float = 0.01,
        min_darks_per_group: int = 3,
        store_uncertainty: bool = False,
        store_mask: bool = False,
        flag_invalid_frames: bool = True,
        flat_limits: dict[str, list[float]] | None = None,
        level_max_sigma: float = 5.0,
        level_min_offset: float = 20.0,
        level_history_limits: dict[str, float] | None = None,
        level_history_min_nights: int = 3,
        flat_history_limits: dict[str, float] | None = None,
    ):
        """Creates a Reduction object for reducing a given observation period.

        Args:
            archive: Archive to fetch raw and calibration frames from. Also the output
                destination, unless output is set.
            pipeline: Science pipeline.
            filenames_calib: Filename pattern for master calibration files.
            min_flats: Minimum number of raw frames to create flat field.
            output: Where to write results. A string is a local directory path; a dict or
                Archive is an output archive. If not set, results are written back to archive.
            create_calibs: If False, no calibration files are created for night.
            calib_science: If False, no science frames are calibrated.
            progress_callback: See ReductionBase.
            dark_exptime_tolerance: Relative tolerance for grouping a night's raw DARK frames
                into per-exptime master series -- see pyobs.utils.exptime_grouping.
            min_darks_per_group: Minimum number of raw frames in a per-exptime DARK group to
                combine a master dark from; smaller groups are skipped individually.
            store_uncertainty: If True, the UNCERT extension is stored in all files written (calibrated science
                frames and master calibration frames, the latter carrying the standard error of the mean of the
                stack). If False, it is removed from them before storing; pipeline steps still see it.
            store_mask: If True, the MASK extension is stored in all files written. If False, it is removed
                before storing.
            flag_invalid_frames: If True, raw bias, dark and flat frames failing the level check are left out of the
                master and marked invalid in the input archive (also if output is set). If False, they are only
                reported.
            flat_limits: Allowed median level [low, high] of raw flats in ADU per instrument. Flats of instruments
                without an entry are not checked.
            level_max_sigma: A raw bias or dark fails if its median is more than this many robust sigma ...
            level_min_offset: ... and more than this many ADU away from the median of the frames of its master.
            level_history_limits: Per instrument, how many ADU the median of a master bias or dark may differ from
                that of other nights before it is reported as deviating. Instruments without an entry are not
                checked. Nothing is marked invalid.
            level_history_min_nights: Nights needed for that comparison.
            flat_history_limits: Per instrument, by how many percent a master flat may change locally (e.g. from new
                dust) compared with the latest earlier one of the same filter and binning, before it is reported as
                deviating. Changes in the corners are only given in the message. Instruments without an entry are
                not checked. Costs the download of one master per flat. Nothing is marked invalid.

        Both extensions are as large as the image data, so a 4096x4096 file grows from ~64 MB to ~150 MB
        uncompressed. With either one on, the archive must accept such uploads (nginx client_max_body_size).
        """
        super().__init__(archive=archive, pipeline=pipeline, min_flats=min_flats, progress_callback=progress_callback)

        self._store_local: str | None = output if isinstance(output, str) else None
        self._output_archive = (
            self._archive if output is None or isinstance(output, str) else get_object(output, Archive)
        )
        self._create_calibs = create_calibs
        self._calib_science = calib_science
        self._dark_exptime_tolerance = dark_exptime_tolerance
        self._min_darks_per_group = min_darks_per_group
        self._store_uncertainty = store_uncertainty
        self._store_mask = store_mask
        self._flag_invalid_frames = flag_invalid_frames
        self._flat_limits = flat_limits or {}
        self._level_max_sigma = level_max_sigma
        self._level_min_offset = level_min_offset
        self._level_history_limits = level_history_limits or {}
        self._level_history_min_nights = level_history_min_nights
        self._flat_history_limits = flat_history_limits or {}
        for name, limits in self._flat_limits.items():
            if len(limits) != 2 or limits[0] >= limits[1]:
                raise ValueError(f"flat_limits for {name} must be [low, high] with low < high.")
        self._instruments_without_limits: set[str] = set()
        self._master_names: set[str] = set()

        # make sure the local output directory exists
        if self._store_local:
            os.makedirs(self._store_local, exist_ok=True)

        # default filename patterns
        self._fmt_calib = FilenameFormatter(filenames_calib)

        # populated by _count_science_frames() at the start of __call__, consumed by _calib_data()
        # so science frames are only listed from the archive once per combination, not twice
        self._science_frame_cache: dict[tuple[str, str, str], list[FrameInfo]] = {}
        self._frames_done = 0
        self._frames_total = 0
        self._frames_calibrated = 0
        self._frames_failed = 0
        self._calibs_failed = 0

    def _prepare_for_storage(self, image: Image) -> Image:
        """Returns the image to write: a copy without the UNCERT/MASK that are not to be stored. A copy, since masters
        stay cached and are used for calibration later."""
        if self._store_uncertainty and self._store_mask:
            return image
        stripped = image.copy()
        if not self._store_uncertainty:
            stripped.uncertainty = None
        if not self._store_mask:
            stripped.mask = None
        return stripped

    async def _store_master_calib(
        self,
        calib: Image,
        image_type: ImageType,
        instrument: str,
        binning: str,
        filter_name: str | None,
        exptime: float | None,
    ) -> None:
        """Formats the filename, saves/uploads, and reports progress for one freshly-combined
        master calibration frame. Shared by _create_master_calib (BIAS/SKYFLAT, one master) and
        _create_master_darks (DARK, one master per exptime group)."""
        calib.format_filename(self._fmt_calib)
        name = calib.header["FNAME"]
        if name in self._master_names:
            log.error(
                "Two master frames of this run are named %s, the second one overwrites the first. "
                "filenames_calib must tell them apart, e.g. with {EXPTIME|darktime}.",
                name,
            )
        self._master_names.add(name)

        # the level of a bias or dark, stored so that later nights can compare with it without downloading the frame
        level: float | None = None
        history: HistoryResult | FlatComparison | None = None
        check: str | None = None
        if image_type in (ImageType.BIAS, ImageType.DARK) and calib.safe_data is not None:
            level = float(np.median(calib.data))
            calib.header["L1LEVEL"] = (level, "Median of master [ADU]")

        # comparison with other nights, which must never keep a master from being stored
        try:
            if image_type == ImageType.SKYFLAT:
                if instrument in self._flat_history_limits:
                    history = await self._check_flat(calib, instrument, binning, filter_name)
                    check = "not checked, no earlier flat" if history is None else str(history)
            elif level is not None and instrument in self._level_history_limits:
                if image_type != ImageType.DARK or exptime is not None:
                    history = await self._check_history(calib, level, image_type, instrument, binning, exptime)
                    check = str(history)
        except Exception:
            log.exception("Could not compare %s with other nights.", name)
            check = "not checked, comparison failed"
        if check is not None:
            log.log(
                logging.WARNING if history is not None and history.deviates else logging.INFO, "%s: %s", name, check
            )

        to_store = self._prepare_for_storage(calib)

        if self._store_local:
            path = os.path.join(self._store_local, calib.header["FNAME"])
            log.info("Storing master calibration frame as %s...", path)
            to_store.writeto(path, overwrite=True)
        else:
            log.info("Uploading master calibration frame as %s...", calib.header["FNAME"])
            await self._output_archive.upload_frames([to_store])

        self._report_progress(
            MasterCalibCreated(
                image_type=image_type,
                instrument=instrument,
                binning=binning,
                filter_name=filter_name,
                filename=calib.header["FNAME"],
                exptime=exptime,
                level=level,
                check=check,
                deviates=history is not None and history.deviates,
            )
        )

    async def _check_history(
        self,
        calib: Image,
        level: float,
        image_type: ImageType,
        instrument: str,
        binning: str,
        exptime: float | None,
    ) -> HistoryResult:
        """Compares a master bias or dark with those of the 30 days before and after it."""
        night = str(calib.header["DAY-OBS"])[:10]
        date_obs = Time(calib.header["DATE-OBS"])
        infos = await self._archive.list_frames(
            start=date_obs - 30 * u.day,
            end=date_obs + 30 * u.day,
            image_type=image_type,
            instrument=instrument,
            binning=binning,
            rlevel=1,
        )
        headers = await self._archive.download_headers(infos)

        # a change of these starts a new history
        keys = ["DET-GAIN", "DET-RON"] + (["DET-TSET"] if image_type == ImageType.DARK else [])
        references = []
        for info, header in zip(infos, headers):
            if "L1LEVEL" not in header or "DAY-OBS" not in header:
                continue
            if any(k in header and k in calib.header and float(header[k]) != float(calib.header[k]) for k in keys):
                continue
            if "DATASEC" in header and "DATASEC" in calib.header and header["DATASEC"] != calib.header["DATASEC"]:
                continue
            references.append(
                HistoryReference(
                    night=str(header["DAY-OBS"])[:10],
                    level=float(header["L1LEVEL"]),
                    exptime=float(header["EXPTIME"]) if image_type == ImageType.DARK else None,
                    reviewed=bool(info.invalid_reason),
                )
            )

        return compare_with_history(
            level,
            night,
            references,
            self._level_history_limits[instrument],
            exptime=exptime,
            min_nights=self._level_history_min_nights,
        )

    async def _check_flat(
        self, calib: Image, instrument: str, binning: str, filter_name: str | None
    ) -> FlatComparison | None:
        """Compares a master flat with the latest one of the 30 days before it, None if there is none."""
        night = str(calib.header["DAY-OBS"])[:10]
        date_obs = Time(calib.header["DATE-OBS"])
        infos = await self._archive.list_frames(
            start=date_obs - 30 * u.day,
            end=date_obs,
            image_type=ImageType.SKYFLAT,
            instrument=instrument,
            binning=binning,
            filter_name=filter_name,
            rlevel=1,
        )
        for info in sorted(infos, key=lambda i: Time(i.dateobs), reverse=True):
            header = (await self._archive.download_headers([info]))[0]
            # not the master of an earlier run of this night, and only with the same readout window
            if str(header.get("DAY-OBS", ""))[:10] in ("", night) or header.get("DATASEC") != calib.header.get(
                "DATASEC"
            ):
                continue
            images = await self._archive.download_frames([info])
            if not images or images[0].safe_data is None or images[0].data.shape != calib.data.shape:
                continue
            return await asyncio.get_running_loop().run_in_executor(
                None,
                compare_flats,
                calib.data,
                images[0].data,
                self._flat_history_limits[instrument],
                str(info.filename),
            )
        return None

    async def _download_checked(
        self,
        infos: list[FrameInfo],
        image_type: ImageType,
        instrument: str,
        binning: str,
        filter_name: str | None = None,
        exptime: float | None = None,
    ) -> tuple[list[Image], int]:
        """Downloads raw calibration frames and applies the level checks to them.

        Returns:
            The images to combine and the number of frames left out.
        """
        # one by one, since download_frames() silently skips unreadable files and images must stay with their infos
        frames: list[tuple[FrameInfo, Image]] = []
        for info in infos:
            frames.extend((info, image) for image in await self._archive.download_frames([info]))

        # darks without an exposure time may mix several, so there is nothing to compare them with
        if image_type == ImageType.DARK and exptime is None:
            return [image for _, image in frames], 0
        if image_type == ImageType.SKYFLAT and instrument not in self._flat_limits:
            if instrument not in self._instruments_without_limits:
                log.info("No flat_limits for instrument %s, not checking its flats.", instrument)
                self._instruments_without_limits.add(instrument)
            return [image for _, image in frames], 0

        loop = asyncio.get_running_loop()
        levels = [await loop.run_in_executor(None, frame_level, image) for _, image in frames]
        if image_type == ImageType.SKYFLAT:
            low, high = self._flat_limits[instrument]
            bad = outside_limits(levels, low, high)
            expected = f"outside {low:.0f}..{high:.0f} ADU"
        else:
            median, sigma = group_statistics(levels)
            bad = group_outliers(levels, self._level_max_sigma, self._level_min_offset)
            expected = f"group median {median:.0f} ADU"
            if self._level_max_sigma * sigma > self._level_min_offset:
                log.warning("Levels of the %s %s frames scatter strongly (sigma %.0f ADU).", binning, image_type, sigma)

        images: list[Image] = []
        dropped = 0
        for (info, image), level, is_bad in zip(frames, levels, bad):
            # a listed frame with a reason was set valid again by a human
            if not is_bad or info.invalid_reason:
                images.append(image)
                continue

            reason = f"auto: {image_type.value} level {level:.0f} ADU, {expected}"
            flagged = False
            if self._flag_invalid_frames:
                log.warning("Leaving out %s (%s).", info.filename, reason)
                dropped += 1
                try:
                    flagged = await self._archive.set_invalid(info, reason)
                except ArchiveError as e:
                    log.warning("Could not mark %s invalid: %s", info.filename, e)
            else:
                log.warning("Frame %s failed the level check (%s).", info.filename, reason)
                images.append(image)

            self._report_progress(
                RawFrameRejected(
                    image_type=image_type,
                    instrument=instrument,
                    binning=binning,
                    filter_name=filter_name,
                    exptime=exptime,
                    filename=info.filename,
                    reason=reason,
                    dropped=self._flag_invalid_frames,
                    flagged=flagged,
                )
            )
        return images, dropped

    @staticmethod
    def _warn_stale_master(dropped: int) -> None:
        if dropped:
            log.warning(
                "No new master after leaving out %d frame(s). An older master made from them stays valid in the "
                'archive: check their "Used in" list and mark it invalid by hand.',
                dropped,
            )

    async def _create_master_calib(
        self, night: str, instrument: str, image_type: ImageType, binning: str, filter_name: str | None = None
    ) -> Image | None:
        """Creates a single master BIAS or SKYFLAT frame. DARK masters are created per-exptime
        by _create_master_darks() instead, since a night's raw darks can span more than one
        exposure time (see #831)."""
        if image_type == ImageType.DARK:
            raise ValueError("DARK masters are created via _create_master_darks(), not this method.")

        # get frames
        infos = await self._archive.list_frames(
            night=night,
            image_type=image_type,
            filter_name=filter_name,
            instrument=instrument,
            binning=binning,
            rlevel=0,
        )

        # log it
        fltr = "" if filter_name is None else " in " + filter_name
        log.info("Found %d %s %s frames%s from instrument %s.", len(infos), binning, image_type, fltr, instrument)

        # if too few, we're finished
        if len(infos) < 3:
            if len(infos) > 0:
                log.warning("Too few (%d) frames found, skipping...", len(infos))
            return None

        # download frames
        images, dropped = await self._download_checked(infos, image_type, instrument, binning, filter_name)
        if len(images) < 3:
            log.warning("Too few (%d) frames found, skipping...", len(images))
            self._warn_stale_master(dropped)
            return None

        # create master
        calib: Image | None = None
        if image_type == ImageType.BIAS:
            # BIAS are easy, just combine
            calib = await self._pipeline.create_master_bias(images, keep_uncertainty=self._store_uncertainty)
            if calib is None:
                log.warning("Could not create master bias.")
                return None

            # store in cache
            self._master_frames[ImageType.BIAS, instrument, binning, None, None] = calib

        elif image_type == ImageType.SKYFLAT:
            # got enough frames?
            if len(images) < self._min_flats:
                log.warning("Not enough flat fields found for combining.")
                self._warn_stale_master(dropped)
                return None

            # for SKYFLATs, we first need a BIAS
            bias = await self._find_master(night, ImageType.BIAS, instrument, binning, None)
            if bias is None:
                log.error("Could not find BIAS frame, skipping...")
                return None

            # combine
            calib = await self._pipeline.create_master_flat(images, bias=bias, keep_uncertainty=self._store_uncertainty)
            if calib is None:
                log.warning("Could not create master flat.")
                return None

            # store in cache
            self._master_frames[ImageType.SKYFLAT, instrument, binning, filter_name, None] = calib

        else:
            raise ValueError("Invalid image type")

        await self._store_master_calib(calib, image_type, instrument, binning, filter_name, None)
        return calib

    async def _create_master_darks(self, night: str, instrument: str, binning: str) -> list[Image]:
        """Creates one master dark per exposure time present in the night's raw DARK frames
        (grouped within self._dark_exptime_tolerance) -- a night can have darks at more than
        one exptime now that DarkBiasScript can match them to the night's science exptimes
        (#831). Frame groups with fewer than self._min_darks_per_group members are skipped
        individually with a warning, rather than aborting dark reduction for this
        instrument/binning entirely.

        If none of the night's raw darks carry EXPTIME at all (a fully legacy instrument, as
        opposed to a handful of untagged frames mixed in with tagged ones), grouping would
        silently produce zero masters -- falls back to combining all of them into a single
        untagged master instead, reproducing this method's pre-#832 behavior.

        Returns:
            The master dark(s) created, longest exptime first (the untagged legacy fallback,
            if it fires, is always the only element).
        """
        infos = await self._archive.list_frames(
            night=night, image_type=ImageType.DARK, instrument=instrument, binning=binning, rlevel=0
        )
        log.info("Found %d %s DARK frames from instrument %s.", len(infos), binning, instrument)
        if not infos:
            return []

        # not-a-number is defensively treated the same as None -- an Archive backed by a numeric
        # column (e.g. pandas) can end up coercing a missing EXPTIME to NaN rather than None
        usable = [i for i in infos if i.exptime is not None and not math.isnan(i.exptime)]
        groups: list[tuple[list[FrameInfo], float | None]]
        if not usable:
            log.warning(
                "None of the %d DARK frames for instrument %s, binning %s carry EXPTIME -- "
                "creating one legacy (untagged) master instead of grouping by exptime.",
                len(infos),
                instrument,
                binning,
            )
            groups = [(infos, None)]
        else:
            if len(usable) < len(infos):
                log.warning("Dropping %d DARK frame(s) with no EXPTIME.", len(infos) - len(usable))
            # longest-first, matching DarkBiasScript's own series order
            by_exptime = sorted(
                group_by_exptime(usable, key=lambda i: i.exptime or 0.0, tolerance=self._dark_exptime_tolerance),
                key=lambda group: statistics.median(i.exptime for i in group if i.exptime is not None),
                reverse=True,
            )
            groups = [(g, statistics.median(i.exptime for i in g if i.exptime is not None)) for g in by_exptime]

        bias = await self._find_master(night, ImageType.BIAS, instrument, binning, None)
        if bias is None:
            log.error("Could not find BIAS frame, skipping darks for instrument %s, binning %s.", instrument, binning)
            return []

        masters: list[Image] = []
        for group, exptime in groups:
            label = "legacy (no exptime)" if exptime is None else f"~{exptime}s"

            if len(group) < self._min_darks_per_group:
                log.warning("Too few (%d) dark frames at %s, skipping...", len(group), label)
                continue

            images, dropped = await self._download_checked(group, ImageType.DARK, instrument, binning, exptime=exptime)
            if len(images) < self._min_darks_per_group:
                log.warning("Too few (%d) dark frames at %s, skipping...", len(images), label)
                self._warn_stale_master(dropped)
                continue

            calib = await self._pipeline.create_master_dark(images, bias=bias, keep_uncertainty=self._store_uncertainty)
            if calib is None:
                log.warning("Could not create master dark at %s.", label)
                continue

            if exptime is not None:
                # EXPTIME may or may not survive ccdproc's sigma-clip combine unchanged -- set
                # it explicitly from the group's own value rather than trusting the combined
                # header. The legacy fallback leaves it as whatever (if anything) the raw
                # frames' own combined header carries -- there is no group value to set it to.
                calib.header["EXPTIME"] = (exptime, "Exposure time [s]")

            self._master_frames[ImageType.DARK, instrument, binning, None, exptime] = calib
            await self._store_master_calib(calib, ImageType.DARK, instrument, binning, None, exptime)
            masters.append(calib)

        return masters

    async def _count_science_frames(self, night: str, options: dict[str, list[Any]]) -> int:
        """Pre-pass: list (not download) OBJECT frames for every instrument/binning/filter
        combination once, caching the results so _calib_data() doesn't have to list them
        again, and return the total count across the whole night for progress reporting."""
        total = 0
        for instrument in options["instruments"]:
            for binning in options["binnings"]:
                for filter_name in options["filters"]:
                    infos = await self._archive.list_frames(
                        night=night,
                        instrument=instrument,
                        image_type=ImageType.OBJECT,
                        binning=binning,
                        filter_name=filter_name,
                        rlevel=0,
                    )
                    self._science_frame_cache[instrument, binning, filter_name] = infos
                    total += len(infos)
        return total

    async def _calib_data(self, night: str, instrument: str, binning: str, filter_name: str) -> None:
        infos = self._science_frame_cache.get((instrument, binning, filter_name), [])
        total = len(infos)
        if total == 0:
            return
        log.info("Calibrating %d OBJECT frames...", total)

        # run all science frames
        for i, info in enumerate(infos, 1):
            log.info("(%d/%d) Calibrating file %s...", i, total, info.filename)

            try:
                # download frame
                images = await self._archive.download_frames([info])
                image = images[0]

                # calibrate
                calibrated = await self._pipeline.calibrate(image)

                # without calibration frames, the image is still raw and must not be stored as reduced
                failed = calibrated.get_meta_safe(CalibrationFailed)
                if failed is not None:
                    raise ValueError(f"Could not calibrate image: {failed.reason}")

                # save/upload
                to_store = self._prepare_for_storage(calibrated)
                if self._store_local:
                    path = os.path.join(self._store_local, calibrated.header["FNAME"])
                    log.info("(%d/%d) Storing calibrated images as %s...", i, total, path)
                    to_store.writeto(path, overwrite=True)
                else:
                    log.info("(%d/%d) Uploading calibrated images as %s...", i, total, calibrated.header["FNAME"])
                    await self._output_archive.upload_frames([to_store])

                self._frames_done += 1
                self._frames_calibrated += 1
                self._report_progress(
                    ScienceFrameProcessed(
                        index=self._frames_done, total=self._frames_total, filename=info.filename, status="ok"
                    )
                )

            except Exception as e:
                log.exception("(%d/%d) Error processing image %s.", i, total, info.filename)
                self._frames_done += 1
                self._frames_failed += 1
                self._report_progress(
                    ScienceFrameProcessed(
                        index=self._frames_done,
                        total=self._frames_total,
                        filename=info.filename,
                        status="error",
                        error=str(e),
                    )
                )

    async def __call__(self, site: str, night: str) -> ReductionResult:
        """Reduces all data im this night."""

        # get options
        log.info("Retrieving configurations for site %s at night %s...", site, night)
        options = await self._archive.list_options(night=night, site=site)
        log.info(
            "Got data for %d instruments, %d binnings, and %d filters.",
            len(options["instruments"]),
            len(options["binnings"]),
            len(options["filters"]),
        )

        # pre-pass: know the total science-frame count up front for progress reporting, and
        # cache the per-combination frame lists so _calib_data() doesn't list them again
        if self._calib_science:
            self._frames_total = await self._count_science_frames(night, options)

        # loop instruments
        for instrument in options["instruments"]:
            log.info("Reducing data for instrument %s...", instrument)

            # loop binnings
            for binning in options["binnings"]:
                # create bias and dark(s)
                if self._create_calibs:
                    try:
                        await self._create_master_calib(night, instrument, ImageType.BIAS, binning)
                    except Exception:
                        log.exception("Error creating master bias for instrument %s, binning %s.", instrument, binning)
                        self._calibs_failed += 1
                    try:
                        await self._create_master_darks(night, instrument, binning)
                    except Exception:
                        log.exception(
                            "Error creating master dark(s) for instrument %s, binning %s.", instrument, binning
                        )
                        self._calibs_failed += 1

                # loop filters
                for filter_name in options["filters"]:
                    # create flat
                    if self._create_calibs:
                        try:
                            await self._create_master_calib(night, instrument, ImageType.SKYFLAT, binning, filter_name)
                        except Exception:
                            log.exception(
                                "Error creating master flat for instrument %s, binning %s, filter %s.",
                                instrument,
                                binning,
                                filter_name,
                            )
                            self._calibs_failed += 1

                    # calibrate science data
                    if self._calib_science:
                        await self._calib_data(night, instrument, binning, filter_name)

        return ReductionResult(
            frames_calibrated=self._frames_calibrated,
            frames_failed=self._frames_failed,
            calibs_failed=self._calibs_failed,
        )


__all__ = ["Reduction"]
