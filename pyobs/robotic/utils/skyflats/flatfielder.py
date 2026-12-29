from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Callable, Coroutine
from enum import Enum
from typing import Any

import astropy.units as u
import numpy as np
from astropy.time import TimeDelta

from pyobs.images import Image
from pyobs.interfaces import (
    IBinning,
    ICamera,
    IExposureTime,
    IFilters,
    IImageType,
    IPointingAltAz,
    ITelescope,
    IWindow,
)
from pyobs.object import Object
from pyobs.utils.enums import ImageType
from pyobs.utils.fits import fitssec
from pyobs.utils.parallel import Future, event_wait
from pyobs.utils.time import Time

from .exptimeeval import ExpTimeEval
from .pointing import SkyFlatsBasePointing

log = logging.getLogger(__name__)


class FlatFielder(Object):
    """Automatized flat-fielding."""

    __module__ = "pyobs.utils.skyflats"

    SLEEP = 10.0
    """Seconds to sleep between test frames."""

    SATURATION_FRAC = 0.9
    """Median counts at or above this fraction of the saturation level are treated as saturated."""

    FEEDFORWARD_LIMITS = (0.5, 2.0)
    """Limits for the factor that the model adds to the exposure time."""

    MAX_SLEEP = 120.0
    """Longest sleep between test frames with the adaptive sleep, in seconds."""

    PRIOR_LIMITS = (0.05, 20.0)
    """Limits for the calibration k of the model: the model may be off by this factor at most."""

    MAX_BAD_FRAMES = 20
    """Finish, if this many flat-fields in a row are not usable (too few counts or too far from the target)."""

    EXIT_MARGIN = 4.0
    """The model-based exit needs the calibrated exposure time this far outside min/max (dusk: above max_exptime times
    this, dawn: below min_exptime divided by this)."""

    class Twilight(Enum):
        DUSK = "dusk"
        DAWN = "dawn"

    class State(Enum):
        INIT = "init"
        WAITING = "waiting"
        TESTING = "testing"
        RUNNING = "running"
        FINISHED = "finished"

    def __init__(
        self,
        functions: str | dict[str, str | dict[str, str]],
        target_count: float = 30000,
        min_exptime: float = 0.5,
        max_exptime: float = 5,
        test_frame: tuple[float, float, float, float] | None = None,
        counts_frame: tuple[float, float, float, float] | None = None,
        allowed_offset_frac: float = 0.2,
        min_counts: int = 100,
        saturation: float | None = None,
        feedforward: bool = False,
        adaptive_sleep: str = "dusk",
        pointing: dict[str, Any] | SkyFlatsBasePointing | None = None,
        callback: Callable[..., Coroutine[Any, Any, None]] | None = None,
        **kwargs: Any,
    ):
        """Initialize a new flat fielder.

        Args:
            functions: Function f(h) for each filter to describe ideal exposure time as a function of solar
                elevation h, i.e. something like exp(-0.9*(h+3.9)). See ExpTimeEval for details.
            target_count: Count rate to aim for.
            min_exptime: Minimum exposure time.
            max_exptime: Maximum exposure time.
            test_frame: Tupel (left, top, width, height) in percent that describe the frame for on-sky testing.
            counts_frame: Tupel (left, top, width, height) in percent that describe the frame for calculating mean
                count rate. Default is the centred half of the frame, (25, 25, 50, 50).
            allowed_offset_frac: Offset from target_count (given in fraction of it) that's still allowed for good
                flat-field
            min_counts: Minimum counts above the bias level in frames.
            saturation: Counts at which the camera saturates. A median at or above 90 % of it is not trusted and the
                exposure time is reduced by the largest allowed factor. If not given, the SATURATE header of the
                image is used, and without it saturation is not checked.
            feedforward: If True, the exposure time for the next frame is also scaled with the change of the model
                function between the middle of the last and the middle of the next exposure (limited to 0.5 to 2).
                This follows the changing sky during the time between two frames.
            adaptive_sleep: "dusk", "both" or "off". Where to use the model for the sleep between test frames and for
                finishing early. The model is calibrated with every valid test frame. The sleep is half the predicted
                time until the flat-fielding window starts (10 to 120 s), instead of always 10 s. The run finishes, if
                the calibrated model is far past the window (more than 4 times max_exptime at dusk, less than a
                quarter of min_exptime at dawn). Without it, a run in TESTING only ends with the module timeout, if the
                frames are never usable.
            pointing: Pointing strategy for the telescope during flat-fielding.
            callback: Callback function for statistics. Called after every counted flat-field with datetime, solalt,
                exptime (exposure time used for the frame), counts (measured median counts), filter_name and binning.
        """
        Object.__init__(self, **kwargs)

        # store stuff
        self._target_count = target_count
        self._min_exptime = min_exptime
        self._max_exptime = max_exptime
        self._test_frame = (45, 45, 10, 10) if test_frame is None else test_frame
        self._counts_frame = (25, 25, 50, 50) if counts_frame is None else counts_frame
        self._allowed_offset_frac = allowed_offset_frac
        self._min_counts = min_counts
        self._saturation = saturation
        self._feedforward = feedforward
        if adaptive_sleep not in ("dusk", "both", "off"):
            raise ValueError('adaptive_sleep must be "dusk", "both" or "off".')
        self._adaptive_sleep = adaptive_sleep
        self._callback = callback

        # parse function
        self._functions = functions
        self._eval = ExpTimeEval(self._observer, functions)

        # abort event
        self._abort = asyncio.Event()

        # pointing
        self._pointing: SkyFlatsBasePointing | None = None
        if pointing is not None:
            self._pointing = (
                pointing
                if isinstance(pointing, SkyFlatsBasePointing)
                else self.pyobs_model_validate(SkyFlatsBasePointing, pointing)
            )

        # state machine
        self._state = FlatFielder.State.INIT

        # current exposure time
        self._exptime = 0.0

        # median of last image
        self._median = 0.0

        # exposures to do
        self._exposures_total = 0
        self._exposures_done = 0
        self._exptime_done = 0.0

        # bias level
        self._bias_level = 0.0

        # calibration of the model: optimal exposure time measured / model, see _update_prior
        self._k = 1.0

        # flat-fields in a row that were not usable
        self._bad_frames = 0

        # seconds between the start of a step and the start of its exposure (window, pointing), last measured
        self._overhead = 0.0

        # which twilight are we in? just init something
        self._twilight = FlatFielder.Twilight.DAWN

        # current request
        self._cur_filter: str | None = None
        self._cur_binning: tuple[int, int] = (1, 1)

    async def __call__(
        self,
        telescope: ITelescope | str,
        camera: ICamera | str,
        filters: IFilters | str | None = None,
        filter_name: str | None = None,
        count: int = 20,
        binning: tuple[int, int] = (1, 1),
    ) -> State:
        """Calls next step in state machine.

        Args:
            telescope: Telescope to use.
            camera: Camera to use.
            filters: Filter wheel to use.
            filter_name: Name of filter to do flat fields in.
            count: Number of flat fields to take.
            binning: Binning for flat fields.

        Returns:
            Current state of flat fielder.
        """

        # camera must support exposure times
        if not await self.has_proxy(camera, IExposureTime):
            raise ValueError("Camera must support exposure times.")

        # store
        self._cur_filter = filter_name
        self._cur_binning = binning
        self._exposures_total = count

        # which state are we in?
        if self._state == FlatFielder.State.INIT:
            # init task
            await self._init_system(telescope, camera, filters)
        elif self._state == FlatFielder.State.WAITING:
            # wait until exposure time reaches good time
            await self._wait()
        elif self._state == FlatFielder.State.TESTING:
            # do actual tests on sky for exposure time
            await self._testing(camera)
        elif self._state == FlatFielder.State.RUNNING:
            # take flat fields
            await self._flat_field(telescope, camera)

        # return current state
        return self._state

    async def reset(self) -> None:
        """Reset flat fielder"""
        self._state = FlatFielder.State.INIT
        self._exposures_done = 0
        self._exptime_done = 0
        self._k = 1.0
        self._bad_frames = 0
        self._abort.clear()
        if self._pointing is not None:
            await self._pointing.reset()

    @property
    def functions(self) -> str | dict[str, str | dict[str, str]]:
        """The exposure-time function(s) as configured."""
        return self._functions

    @property
    def min_exptime(self) -> float:
        """Minimum exposure time for a flat-field."""
        return self._min_exptime

    @property
    def max_exptime(self) -> float:
        """Maximum exposure time for a flat-field."""
        return self._max_exptime

    @property
    def has_filters(self) -> bool:
        """Returns True, if functions are based on filters."""
        return len(self._eval.filters) > 0

    @property
    def image_count(self) -> int:
        return self._exposures_done

    @property
    def total_exptime(self) -> float:
        return self._exptime_done

    def _initial_check(self) -> bool:
        """Do a quick initial check.

        Returns:
            False, if flat-field time for this filter is over, True otherwise.
        """

        # get solar elevation and evaluate function
        sun_alt, self._exptime = self._eval_function(Time.now())
        self._k = 1.0
        log.info(
            "Calculated optimal exposure time of %.2fs in %dx%d at solar elevation of %.2f°.",
            self._exptime,
            self._cur_binning[0],
            self._cur_binning[1],
            sun_alt,
        )

        # then evaluate exposure time within a larger range
        state = self._eval_exptime(self._min_exptime * 0.5, self._max_exptime * 2.0)
        if state > 0:
            log.info("Missed flat-fielding time, finishing task...")
            self._state = FlatFielder.State.FINISHED
            return False
        else:
            log.info("Flat-field time is still coming, keep going...")
            return True

    async def _init_system(
        self, telescope: ITelescope | str, camera: ICamera | str, filters: IFilters | str | None = None
    ) -> None:
        """Initialize whole system."""

        # which twilight are we in?
        if self._observer is None:
            raise ValueError("No observer given.")
        sun = self.observer.sun_altaz(Time.now())
        sun_10min = self.observer.sun_altaz(Time.now() + TimeDelta(10 * u.minute))
        self._twilight = (
            FlatFielder.Twilight.DUSK if sun_10min.alt.degree < sun.alt.degree else FlatFielder.Twilight.DAWN
        )
        log.info("We are currently in %s twilight.", self._twilight.value)

        # do initial check
        if not self._initial_check():
            return

        # set binning
        async with self.safe_proxy(camera, IBinning) as cam:
            if cam is not None:
                log.info("Setting binning to %dx%d...", self._cur_binning[0], self._cur_binning[1])
                await cam.set_binning(*self._cur_binning)

        # get bias level
        self._bias_level = await self._get_bias(camera)

        # move telescope
        future_track: Coroutine[Any, Any, None] | None
        if self._pointing is not None:
            async with self.proxy(telescope, IPointingAltAz) as tel:
                future_track = self._pointing(tel)
        else:
            future_track = None

        # get filter from first step and set it, a camera without a filter wheel only has the name
        future_filter: asyncio.Task[Any] | Future
        if self._cur_filter is not None and filters is not None:
            async with self.proxy(filters, IFilters) as fltr:
                log.info("Setting filter to %s...", self._cur_filter)
                future_filter = asyncio.create_task(fltr.set_filter(self._cur_filter))
        else:
            future_filter = Future(empty=True)

        # wait for both
        await Future.wait_all([future_track, future_filter])
        log.info("Finished initializing system.")

        # change stats
        log.info("Waiting for flat-field time...")
        self._state = FlatFielder.State.WAITING

    async def _get_bias(self, camera: ICamera | str) -> float:
        """Take bias image to determine bias level.

        Returns:
            Median bias level.
        """
        log.info("Taking BIAS image to determine median level...")

        # set full frame
        async with self.safe_proxy(camera, IWindow) as cam:
            if cam is not None:
                cap = cam.get_capabilities(IWindow)
                if cap is not None:
                    await cam.set_window(
                        cap.full_frame_x, cap.full_frame_y, cap.full_frame_width, cap.full_frame_height
                    )

        # take image
        async with self.safe_proxy(camera, IExposureTime) as cam:
            if cam is not None:
                await cam.set_exposure_time(0.0)
        async with self.safe_proxy(camera, IImageType) as cam:
            if cam is not None:
                await cam.set_image_type(ImageType.BIAS)
        async with self.proxy(camera, ICamera) as cam:
            filename = await cam.grab_data(broadcast=False)

        # download image
        bias = await self.vfs.read_image(filename)
        avg = float(np.median(bias.data))

        # return it
        log.info("Found median BIAS level of %.2f...", avg)
        return avg

    async def _wait(self) -> None:
        """Wait for flat-field time."""

        # get solar elevation and evaluate function
        sun_alt, self._exptime = self._eval_function(Time.now())
        log.info(
            "Calculated optimal exposure time of %.2fs in %dx%d at solar elevation of %.2f°.",
            self._exptime,
            self._cur_binning[0],
            self._cur_binning[1],
            sun_alt,
        )

        # then evaluate exposure time within a larger range
        state = self._eval_exptime(self._min_exptime * 0.5, self._max_exptime * 2.0)
        if state < 0:
            log.info("Sleeping a little...")
            await event_wait(self._abort, FlatFielder.SLEEP)
        elif state == 0:
            log.info("Starting to take test flat-fields...")
            self._state = FlatFielder.State.TESTING
        else:
            log.info("Missed flat-fielding time, finish task...")
            self._state = FlatFielder.State.FINISHED

    def _eval_function(self, time: Time) -> tuple[float, float]:
        """Evaluate function for given filter at given time.

        Args:
            time: Time to evaluate function at.

        Returns:
            Estimated exposure time.
        """

        # get solar elevation and evaluate exptime
        if self._observer is None:
            raise ValueError("No observer given.")
        sun = self.observer.sun_altaz(time)
        exptime = self._eval(sun.alt.degree, binning=self._cur_binning, filter_name=self._cur_filter)

        # return solar altitude and exposure time
        return float(sun.alt.degree), exptime

    def _eval_exptime(self, min_exptime: float | None = None, max_exptime: float | None = None) -> int:
        """Evaluates current exposure time. Sets new state or waits of necessary.

        Returns:
            -1, if we have to wait, 0 during flat-field time and 1 if it has passed.
        """

        # no min/max given?
        if min_exptime is None:
            min_exptime = self._min_exptime
        if max_exptime is None:
            max_exptime = self._max_exptime

        # need to wait, change status or are we finished?
        if (self._twilight == FlatFielder.Twilight.DUSK and self._exptime > max_exptime) or (
            self._twilight == FlatFielder.Twilight.DAWN and self._exptime < min_exptime
        ):
            # in DUSK, if exptime is greater than max exptime, we're past flatfielding time
            # in DAWN, if exptime is less than min exptime, we're past flatfielding time
            return 1
        elif (self._twilight == FlatFielder.Twilight.DUSK and self._exptime < min_exptime) or (
            self._twilight == FlatFielder.Twilight.DAWN and self._exptime > max_exptime
        ):
            # in DUSK, if exptime is less than max exptime, we still need to wait
            # in DAWN, if exptime is greater than min exptime, we still need to wait
            return -1
        else:
            # otherwise it seems that we're in the middle of flat-fielding time
            return 0

    async def _testing(self, camera: ICamera | str) -> None:
        """Take flat-fields but don't store them."""

        # set window
        t_enter = Time.now()
        await self._set_window(camera, testing=True)

        # do exposures, do not broadcast while testing
        start = Time.now()
        self._overhead = (start - t_enter).to_value(u.second)
        exptime_used = self._exptime
        log.info("Exposing test flat field for %.2fs...", exptime_used)
        filename = await self._take_image(camera, broadcast=False)

        # analyse image
        await self._analyse_image(filename, start + TimeDelta(exptime_used / 2.0 * u.second), exptime_used)

        # then evaluate exposure time
        state = self._eval_exptime()
        if state < 0:
            adaptive = self._adaptive_active()
            if adaptive and self._past_window():
                log.info("Calibrated model says flat-fielding time is far over, finish task...")
                self._state = FlatFielder.State.FINISHED
                return
            sleep = self._sleep_time() if adaptive else FlatFielder.SLEEP
            log.info("Sleeping %.0fs...", sleep)
            now = Time.now()
            self._exptime *= self._model_ratio(now, now + TimeDelta(sleep * u.second), force=adaptive)
            await event_wait(self._abort, sleep)
        elif state == 0:
            log.info("Starting to store flat-fields...")
            self._state = FlatFielder.State.RUNNING
        else:
            log.info("Missed flat-fielding time, finish task...")
            self._state = FlatFielder.State.FINISHED

    async def _take_image(self, camera: ICamera | str, broadcast: bool = True) -> str:
        async with self.safe_proxy(camera, IExposureTime) as cam:
            if cam is not None:
                await cam.set_exposure_time(float(self._exptime))
        async with self.safe_proxy(camera, IImageType) as cam:
            if cam is not None:
                await cam.set_image_type(ImageType.SKYFLAT)
        async with self.proxy(camera, ICamera) as cam:
            filename = await cam.grab_data(broadcast=broadcast)
        return filename

    async def _set_window(self, camera: ICamera | str, testing: bool) -> None:
        """Set camera window.

        Args:
            testing: Whether we're in testing mode or not.
        """
        async with self.safe_proxy(camera, IWindow) as cam:
            if cam is not None:
                # get full frame
                cap = cam.get_capabilities(IWindow)
                left, top, width, height = (
                    (cap.full_frame_x, cap.full_frame_y, cap.full_frame_width, cap.full_frame_height)
                    if cap is not None
                    else (0, 0, 0, 0)
                )

                # if testing, take test frame, otherwise use full frame
                if testing:
                    left, top, width, height = (
                        int(left + self._test_frame[0] / 100 * width),
                        int(top + self._test_frame[1] / 100 * height),
                        int(self._test_frame[2] / 100 * width),
                        int(self._test_frame[3] / 100 * height),
                    )

                # set it
                log.info("Setting camera window to %dx%d at %d,%d...", width, height, left, top)
                await cam.set_window(left, top, width, height)

    async def _analyse_image(
        self, filename: str, mid_exposure: Time | None = None, exptime_used: float | None = None
    ) -> bool:
        """Analyze image and return whether it's okay.

        Args:
            filename: Filename of image.
            mid_exposure: Time of the middle of the exposure, needed for the feedforward.
            exptime_used: Exposure time that was used for the image, needed for the feedforward.

        Returns:
            Whether flat-field is okay.
        """

        # download image
        flat_field = await self.vfs.read_image(filename)
        if flat_field is None:
            return False

        # get median from image
        self._median = self._get_image_median(flat_field, self._counts_frame)
        log.info("Got a flat field with median counts of %.2f.", self._median)

        # if count rate is too low, don't use this image to calculate new exposure time
        if self._median - self._bias_level < self._min_counts:
            log.warning("Median counts (%.0f) too low, retrying last image with same exposure time...", self._median)
            return False

        else:
            # calculate deviation from target counts
            frac = abs(1.0 - self._median / self._target_count)

            # saturated? then the median says little about the real count rate
            saturated = self._is_saturated(flat_field, self._median)
            if saturated:
                log.warning("Median counts (%.0f) are close to saturation, reducing exposure time...", self._median)

            # calibrate the model with this frame
            if not saturated:
                self._update_prior(mid_exposure, exptime_used)

            # calculate new exposure time
            ratio = self._feedforward_ratio(mid_exposure, exptime_used if exptime_used is not None else self._exptime)
            self._calc_new_exptime(ratio, saturated)

            # log and return
            if frac > self._allowed_offset_frac:
                log.info(
                    "Deviation from target count (%.1f%%) is larger than allowed, retrying last image...", frac * 100.0
                )
                return False
            else:
                log.info("Calculated new exposure time to be %.2fs.", self._exptime)
                return True

    @staticmethod
    def _get_image_median(image: Image, frame: tuple[float, float, float, float] | None = None) -> float:
        """Returns median of image after trimming it to TRIMSEC and to given frame.

        Args:
            image: Image to calculate median for.
            frame: Frame coordinates as (left, top, width, height) in percent of full frame.

        Returns:
            Median of image.
        """

        # trim image to TRIMSEC
        data = fitssec(image, "TRIMSEC")

        # cut to frame
        if frame is not None:
            height, width = data.shape
            data = data[
                int(frame[1] / 100 * height) : int((frame[1] + frame[3]) / 100 * height),
                int(frame[0] / 100 * width) : int((frame[0] + frame[2]) / 100 * width),
            ]

        # return median
        return float(np.median(data))

    def _is_saturated(self, image: Image, median: float) -> bool:
        """Whether the median is so close to the saturation level that it cannot be trusted.

        Args:
            image: Image the median was taken from.
            median: Median counts.

        Returns:
            True, if the saturation level is known and the median is at or above 90 % of it.
        """
        level = self._saturation
        if level is None:
            level = image.header.get("SATURATE")
        if level is None:
            return False
        return median >= FlatFielder.SATURATION_FRAC * level

    def _model_ratio(self, start: Time, end: Time, force: bool = False) -> float:
        """Ratio of the model exposure time at end and at start.

        Only the change of the model is used, not its absolute value, so a model that is off by a constant factor does
        not matter.

        Args:
            start: Time to start from.
            end: Time to go to.
            force: Also use the model, if the feedforward is off.

        Returns:
            Ratio, limited to 0.5 to 2. 1.0, if the feedforward is off or the model gives no usable values.
        """
        if not (self._feedforward or force) or self._observer is None:
            return 1.0

        used = self._eval_function(start)[1]
        following = self._eval_function(end)[1]
        if not (math.isfinite(used) and math.isfinite(following) and used > 0.0 and following > 0.0):
            return 1.0
        low, high = FlatFielder.FEEDFORWARD_LIMITS
        return min(high, max(low, following / used))

    def _feedforward_ratio(self, mid_exposure: Time | None, exptime_used: float) -> float:
        """Ratio of the model exposure time between the middle of the next and of the last exposure.

        The sky changes between the middle of the last exposure and the middle of the next one: the time that is left
        of the last exposure, readout and analysis, the window and pointing before the next exposure (as measured last
        time) and half of the next exposure. The sleep between test frames is handled in _testing.

        Args:
            mid_exposure: Time of the middle of the last exposure.
            exptime_used: Exposure time of the last exposure.

        Returns:
            Factor for the next exposure time, between 0.5 and 2. 1.0, if the feedforward is not available or off.
        """
        if mid_exposure is None:
            return 1.0
        next_mid = Time.now() + TimeDelta((self._overhead + exptime_used / 2.0) * u.second)
        return self._model_ratio(mid_exposure, next_mid)

    def _adaptive_active(self) -> bool:
        """Whether the adaptive sleep and the model-based exit are used in the current twilight."""
        if self._adaptive_sleep == "off" or self._observer is None:
            return False
        return self._adaptive_sleep == "both" or self._twilight == FlatFielder.Twilight.DUSK

    def _update_prior(self, mid_exposure: Time | None, exptime_used: float | None) -> None:
        """Calibrate the model with a valid frame: k = optimal exposure time measured / model.

        Only frames that can tell the optimal exposure time are used (counts above bias + min_counts, not saturated).
        Frames that cannot leave k as it is.

        Args:
            mid_exposure: Time of the middle of the exposure.
            exptime_used: Exposure time that was used for the image.
        """
        if mid_exposure is None or exptime_used is None or self._observer is None:
            return
        signal = self._median - self._bias_level
        if signal <= 0:
            return
        model = self._eval_function(mid_exposure)[1]
        if not (math.isfinite(model) and model > 0.0):
            return
        measured = exptime_used * (self._target_count - self._bias_level) / signal
        low, high = FlatFielder.PRIOR_LIMITS
        self._k = min(high, max(low, measured / model))

    def _calibrated(self, time: Time) -> float:
        """Calibrated model exposure time: k times the model."""
        return self._k * self._eval_function(time)[1]

    def _past_window(self) -> bool:
        """Whether the calibrated model is far past the flat-fielding window (see EXIT_MARGIN)."""
        exptime = self._calibrated(Time.now())
        if not math.isfinite(exptime) or exptime <= 0.0:
            return False
        if self._twilight == FlatFielder.Twilight.DUSK:
            return exptime > FlatFielder.EXIT_MARGIN * self._max_exptime
        return exptime < self._min_exptime / FlatFielder.EXIT_MARGIN

    def _sleep_time(self) -> float:
        """Sleep until the flat-fielding window: half of the predicted time, between SLEEP and MAX_SLEEP seconds.

        The calibrated model is looked at 10, 20, 40, ... seconds ahead, the first crossing of min_exptime (dusk) or
        max_exptime (dawn) is interpolated in log(exposure time), which is about linear in time. Half of the time is
        slept, so even a wrong slope only makes the next test frame come earlier, never later than the window.
        """
        dusk = self._twilight == FlatFielder.Twilight.DUSK
        limit = self._min_exptime if dusk else self._max_exptime
        now = Time.now()
        previous_dt = 0.0
        previous = self._calibrated(now)
        if not math.isfinite(previous) or previous <= 0.0:
            return FlatFielder.SLEEP
        horizon = FlatFielder.SLEEP
        while horizon <= 4096.0:
            current = self._calibrated(now + TimeDelta(horizon * u.second))
            if not math.isfinite(current) or current <= 0.0:
                return FlatFielder.SLEEP
            if (dusk and current >= limit) or (not dusk and current <= limit):
                if previous == current:
                    predicted = horizon
                else:
                    predicted = previous_dt + (horizon - previous_dt) * math.log(limit / previous) / math.log(
                        current / previous
                    )
                predicted = min(horizon, max(previous_dt, predicted))
                return min(FlatFielder.MAX_SLEEP, max(FlatFielder.SLEEP, 0.5 * predicted))
            previous_dt, previous = horizon, current
            horizon *= 2.0
        return FlatFielder.MAX_SLEEP

    def _calc_new_exptime(self, ratio: float = 1.0, saturated: bool = False) -> None:
        """Calculate new exposure time.

        Args:
            ratio: Factor from the model for the time until the next exposure (see _feedforward_ratio).
            saturated: If True, the median is not trusted and the exposure time is reduced by the largest factor.
        """
        # calculate factor for new exposure time
        denom = self._median - self._bias_level
        if saturated:
            # the real count rate is at least as high as measured, but could be much higher
            factor = 0.1
        elif denom <= 0:
            # median at or below bias level -- signal is indistinguishable from bias,
            # so aim for the largest allowed increase in exposure time
            factor = 10.0
        else:
            factor = (self._target_count - self._bias_level) / denom * ratio

        # limit factor to 0.1-10
        factor = min(10.0, max(0.1, factor))

        # calculate next exposure time
        self._exptime *= factor

    async def _flat_field(self, telescope: ITelescope | str, camera: ICamera | str) -> None:
        """Take flat-fields."""

        # set window
        t_enter = Time.now()
        await self._set_window(camera, testing=False)

        # move telescope
        if self._pointing is not None:
            async with self.proxy(telescope, IPointingAltAz) as tel:
                await self._pointing(tel)

        # do exposures, do not broadcast while testing
        now = Time.now()
        self._overhead = (now - t_enter).to_value(u.second)
        exptime_used = self._exptime
        log.info(
            "Exposing flat field %d/%d for %.2fs...", self._exposures_done + 1, self._exposures_total, exptime_used
        )
        filename = await self._take_image(camera)

        # analyse image, this also calculates the exposure time for the next frame
        good = await self._analyse_image(filename, now + TimeDelta(exptime_used / 2.0 * u.second), exptime_used)
        self._bad_frames = 0 if good else self._bad_frames + 1
        if self._bad_frames >= FlatFielder.MAX_BAD_FRAMES:
            log.error("%d flat-fields in a row were not usable, finish task...", self._bad_frames)
            self._state = FlatFielder.State.FINISHED
            return
        if good:
            # increase count
            self._exptime_done += exptime_used
            self._exposures_done += 1

            # call callback, also for the last flat-field
            if self._callback is not None:
                if self._observer is None:
                    raise ValueError("No observer given.")
                sun = self.observer.sun_altaz(now + TimeDelta(exptime_used / 2.0 * u.second))
                await self._callback(
                    datetime=now.isot,
                    solalt=sun.alt.degree,
                    exptime=exptime_used,
                    counts=self._median,
                    filter_name=self._cur_filter,
                    binning=self._cur_binning,
                )

            # quit here, if finished
            if self._exposures_done >= self._exposures_total:
                log.info("Finished all requested flat-fields..")
                self._state = FlatFielder.State.FINISHED
                return

        # then evaluate exposure time
        state = self._eval_exptime()
        if state < 0:
            log.info("Going back to testing...")
            self._state = FlatFielder.State.TESTING
        elif state == 0:
            pass
        else:
            log.info("Missed flat-fielding time, finish task...")
            self._state = FlatFielder.State.FINISHED

    async def abort(self) -> None:
        """Abort current actions."""
        self._abort.set()


__all__ = ["FlatFielder"]
