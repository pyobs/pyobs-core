import asyncio
import logging
from enum import Enum
from typing import Any

from pyobs.events import BadWeatherEvent, Event, RoofClosingEvent
from pyobs.interfaces import (
    BinningState,
    FilterState,
    FlatFieldCapabilities,
    IBinning,
    ICamera,
    IFilters,
    IFlatField,
    IMotion,
    IReady,
    IResettable,
    ITelescope,
    MotionState,
    ReadyState,
)
from pyobs.modules import Module, timeout
from pyobs.robotic.utils.skyflats import FlatFielder
from pyobs.utils import exceptions as exc
from pyobs.utils.enums import MotionStatus
from pyobs.utils.publisher import CsvPublisher

log = logging.getLogger(__name__)


class FlatField(Module, IFlatField, IBinning, IFilters):
    """Module for auto-focusing a telescope."""

    __module__ = "pyobs.modules.flatfield"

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
        telescope: str | ITelescope,
        camera: str | ICamera,
        flat_fielder: dict[str, Any] | FlatFielder,
        filters: str | IFilters | None = None,
        log_file: str | None = None,
        stop_telescope: bool = True,
        **kwargs: Any,
    ):
        """Initialize a new flat fielder.

        Args:
            telescope: Name of ITelescope.
            camera: Name of ICamera.
            flat_fielder: Flat field object to use.
            filters: Name of IFilters, if any.
            log_file: Name of file to store flat field log in.
            stop_telescope: Whether to stop the telescope at the end of each series. Disable this, if another module
                takes flat-fields with the same telescope at the same time.
        """
        Module.__init__(self, **kwargs)

        # store telescope, camera, and filters
        self._telescope = telescope
        self._camera = camera
        self._filter_wheel = filters
        self._stop_telescope = stop_telescope
        self._abort = asyncio.Event()
        self._running = False

        # flat fielder
        self._flat_fielder = self.get_object(flat_fielder, FlatFielder, callback=self.callback)

        # init log file
        self._publisher = None if log_file is None else CsvPublisher(log_file)

        # init binning and filter
        self._binning = (1, 1)
        self._filter: str | None = None

        # need to add IFilters interface?
        if self._filter_wheel is not None:
            # check filters
            if not self._flat_fielder.has_filters:
                raise ValueError("Filter wheel module given in config, but no filters in functions.")

            # add it
            # self.__class__ = type('FlatFieldFilter', (FlatField, IFilters), {})

        # register exceptions
        if isinstance(camera, str):
            self._register_exception(
                exc.RemoteError, 3, timespan=600, module=camera, callback=self._default_remote_error_callback
            )
        if isinstance(telescope, str):
            self._register_exception(
                exc.RemoteError, 3, timespan=600, module=telescope, callback=self._default_remote_error_callback
            )
        if isinstance(filters, str):
            self._register_exception(
                exc.RemoteError, 3, timespan=600, module=filters, callback=self._default_remote_error_callback
            )

    async def open(self) -> None:
        """Open module"""
        await Module.open(self)

        # subscribe to events
        if self._comm:
            await self.comm.register_event(BadWeatherEvent, self._abort_weather)
            await self.comm.register_event(RoofClosingEvent, self._abort_weather)

        # publish the exposure-time functions and limits, so that schedulers do not need their own copy
        await self.comm.set_capabilities(
            IFlatField,
            FlatFieldCapabilities(
                functions=self._flat_fielder.functions,
                min_exptime=self._flat_fielder.min_exptime,
                max_exptime=self._flat_fielder.max_exptime,
            ),
        )

        # publish initial states
        await self.comm.set_state(IBinning, BinningState(x=self._binning[0], y=self._binning[1]))
        # publish even with no filter selected yet, so the pubsub node exists for anything that
        # subscribes to it (see IMotion below) -- otherwise, since nothing sets self._filter until
        # set_filter() is called, this node would never be created on a fresh start
        await self.comm.set_state(IFilters, FilterState(filter=self._filter or ""))
        await self.comm.set_state(IReady, ReadyState(ready=True))
        # IFilters extends IMotion, but FlatField isn't itself a moving device -- publish a
        # static state so the pubsub node exists for anything that subscribes to it
        await self.comm.set_state(IMotion, MotionState(status=MotionStatus.IDLE))

    async def close(self) -> None:
        """Close module."""
        await Module.close(self)
        self._abort.set()

    async def callback(
        self, datetime: str, solalt: float, exptime: float, counts: float, filter_name: str, binning: tuple[int, int]
    ) -> None:
        """Callback for flat-field class to call with statistics."""
        # write log
        if self._publisher is not None:
            await self._publisher(
                datetime=datetime, solalt=solalt, exptime=exptime, counts=counts, filter=filter_name, binning=binning[0]
            )

    async def list_binnings(self, **kwargs: Any) -> list[tuple[int, int]]:
        """List available binnings.

        Returns:
            List of available binnings as (x, y) tuples.
        """
        async with self.proxy(self._camera, IBinning) as proxy:
            cap = proxy.get_capabilities(IBinning)
            return [(b.x, b.y) for b in cap.binnings] if cap is not None else []

    async def set_binning(self, x: int, y: int, **kwargs: Any) -> None:
        """Set the camera binning.

        Args:
            x: X binning.
            y: Y binning.

        Raises:
            ValueError: If binning could not be set.
        """
        self._binning = (x, y)
        await self.comm.set_state(IBinning, BinningState(x=x, y=y))

    async def list_filters(self, **kwargs: Any) -> list[str]:
        """List available filters.

        Returns:
            List of available filters.
        """
        async with self.proxy(self._filter_wheel, IFilters) as proxy:
            cap = proxy.get_capabilities(IFilters)
            return cap.filters if cap is not None else []

    async def set_filter(self, filter_name: str, **kwargs: Any) -> None:
        """Set the current filter.

        Args:
            filter_name: Name of filter to set.
        """
        self._filter = filter_name
        await self.comm.set_state(IFilters, FilterState(filter=filter_name))

    @timeout(3600)
    async def flat_field(self, count: int = 20, **kwargs: Any) -> tuple[int, float]:
        """Do a series of flat fields in the given filter.

        Args:
            count: Number of images to take

        Returns:
            Number of images actually taken and total exposure time in seconds

        Raises:
            DeviceBusyError: If a flat-fielding run is already in progress.
        """

        # check
        if self._running:
            raise exc.DeviceBusyError("Already running.")
        self._running = True

        try:
            # start
            log.info("Performing flat fielding...")
            self._abort = asyncio.Event()

            # reset
            await self._flat_fielder.reset()

            # reset camera to defaults
            async with self.safe_proxy(self._camera, IResettable) as camera:
                if camera:
                    log.info("Resetting camera to defaults...")
                    await camera.reset()

            # run until state is finished or we aborted
            state = None
            while state != FlatFielder.State.FINISHED:
                async with self.proxy(self._telescope, ITelescope) as telescope:
                    # can we run?
                    ready_state = telescope.get_state(IReady)
                    if ready_state is None or not ready_state.ready:
                        log.error("Telescope not in valid state, aborting...")
                        return self._flat_fielder.image_count, self._flat_fielder.total_exptime
                    if self._abort.is_set():
                        log.warning("Aborting flat-fielding...")
                        return self._flat_fielder.image_count, self._flat_fielder.total_exptime

                # do step
                state = await self._flat_fielder(
                    self._telescope,
                    self._camera,
                    count=count,
                    binning=self._binning,
                    filters=self._filter_wheel,
                    filter_name=self._filter,
                )

            # stop telescope
            if self._stop_telescope:
                log.info("Stopping telescope...")
                async with self.proxy(self._telescope, ITelescope) as telescope:
                    await telescope.stop_motion()
            log.info("Flat-fielding finished.")

            # return number of taken images
            return int(self._flat_fielder.image_count), float(self._flat_fielder.total_exptime)

        finally:
            self._running = False

    @timeout(20)
    async def abort(self, **kwargs: Any) -> None:
        """Abort current actions."""
        self._abort.set()
        await self._flat_fielder.abort()

    async def _abort_weather(self, event: Event, sender: str, **kwargs: Any) -> bool:
        """Abort on bad weather."""
        await self.abort()
        return True

    async def init(self, **kwargs: Any) -> None:
        pass

    async def park(self, **kwargs: Any) -> None:
        pass

    async def stop_motion(self, device: str | None = None, **kwargs: Any) -> None:
        pass


__all__ = ["FlatField"]
