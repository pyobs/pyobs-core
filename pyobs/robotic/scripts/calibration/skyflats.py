from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Annotated, cast

from pydantic import Field

from pyobs.comm.proxy import Proxy
from pyobs.interfaces import IBinning, IFilters, IFlatField, IReady, IRoof, ITelescope
from pyobs.robotic.scripts import Script
from pyobs.robotic.utils.skyflats.priorities.base import SkyflatPriorities
from pyobs.robotic.utils.skyflats.scheduler import Scheduler, SchedulerItem
from pyobs.utils.time import Time

if TYPE_CHECKING:
    from pyobs.robotic.task import TaskData

log = logging.getLogger(__name__)


FlatFunctions = str | dict[str, str | dict[str, str]]

DEFAULT_MIN_EXPTIME = 0.5
DEFAULT_MAX_EXPTIME = 5.0


class SkyFlatsScript(Script):
    """Script for scheduling and running skyflats using an IFlatField module."""

    roof: Annotated[str, IRoof] = Field(description="Name of the roof module, checked to be open before starting.")
    telescope: Annotated[str, ITelescope] = Field(
        description="Name of the telescope module, checked to be ready before starting."
    )
    flatfield: Annotated[str, IBinning, IFilters, IFlatField] = Field(
        description="Name of the module that takes the flat-field exposures."
    )
    functions: FlatFunctions | None = Field(
        default=None,
        description=(
            "Exposure-time function(s) of solar altitude `h` in degrees, e.g. 'exp(-0.9*(h+3.9))'. "
            "Either a single expression for all filters/binnings, a dict keyed by binning ('1x1') or "
            "filter, or a nested dict of binning -> filter -> expression. Leave empty to use the ones "
            "the flat-field module is configured with."
        ),
    )
    priorities: SkyflatPriorities = Field(description="Strategy for prioritizing filter/binning combinations.")
    min_exptime: float | None = Field(
        default=None,
        description=(
            "Minimum acceptable exposure time in seconds. Leave empty to use the one the flat-field module "
            f"is configured with (or {DEFAULT_MIN_EXPTIME} s, if it does not tell)."
        ),
    )
    max_exptime: float | None = Field(
        default=None,
        description=(
            "Maximum acceptable exposure time in seconds. Leave empty to use the one the flat-field module "
            f"is configured with (or {DEFAULT_MAX_EXPTIME} s, if it does not tell)."
        ),
    )
    timespan: float = Field(default=7200, description="Time span in seconds to schedule flats over.")
    filter_change: float = Field(default=30, description="Estimated time in seconds to change a filter.")
    count: int = Field(default=20, description="Number of exposures to take per filter/binning combination.")
    readout: dict[str, float] | None = Field(
        default=None,
        description='Readout time in seconds per binning, keyed as "BxB" (e.g. "2x2"). Assumes 0s if unset.',
    )

    async def can_run(self, data: TaskData | None) -> bool:
        """Whether this config can currently run.

        Returns:
            True if script can run now.
        """

        # get modules
        if not await self.comm.has_proxy(self.roof, IRoof):
            self._cant_run_reason = "No roof found."
            return False
        if not await self.comm.has_proxy(self.telescope, ITelescope):
            self._cant_run_reason = "No telescope found."
            return False
        if not await self.comm.has_proxy(self.flatfield, IFlatField):
            self._cant_run_reason = "No flatfielder found."
            return False

        # we need an open roof and a working telescope
        async with self.comm.proxy(self.roof, IRoof) as roof:
            ready_state = roof.get_state(IReady)
            if ready_state is None or not ready_state.ready:
                self._cant_run_reason = "Roof not ready."
                return False
        async with self.comm.proxy(self.telescope, ITelescope) as telescope:
            ready_state = telescope.get_state(IReady)
            if ready_state is None or not ready_state.ready:
                self._cant_run_reason = "Telescope not ready."
                return False

        # seems alright
        self._cant_run_reason = None
        return True

    async def _exposure_settings(self) -> tuple[FlatFunctions, float, float]:
        """Functions and exposure time limits: the script's own values, then what the flat-field module advertises.

        Returns:
            Functions, minimum and maximum exposure time.

        Raises:
            ValueError: If there are no functions, neither in the script nor in the flat-field module.
        """
        functions = self.functions or None
        min_exptime = self.min_exptime
        max_exptime = self.max_exptime

        # ask the module only for what the script does not set
        if functions is None or min_exptime is None or max_exptime is None:
            async with self.comm.proxy(self.flatfield, IFlatField) as flatfield:
                caps = await cast(Proxy, flatfield).wait_for_capabilities(IFlatField)
            if caps is not None:
                functions = caps.functions if functions is None else functions
                min_exptime = caps.min_exptime if min_exptime is None else min_exptime
                max_exptime = caps.max_exptime if max_exptime is None else max_exptime

        if functions is None:
            raise ValueError(f"No exposure-time functions: set them in the script or in module {self.flatfield}.")
        return (
            functions,
            DEFAULT_MIN_EXPTIME if min_exptime is None else min_exptime,
            DEFAULT_MAX_EXPTIME if max_exptime is None else max_exptime,
        )

    async def run(self, data: TaskData | None) -> None:
        """Run script.

        Raises:
            InterruptedError: If interrupted
            ValueError: If there are no exposure-time functions.
        """

        # functions and limits
        functions, min_exptime, max_exptime = await self._exposure_settings()

        # create scheduler
        scheduler = Scheduler(
            functions,
            self.priorities,
            self.observer,
            min_exptime=min_exptime,
            max_exptime=max_exptime,
            timespan=self.timespan,
            filter_change=self.filter_change,
            count=self.count,
            readout=self.readout,
        )

        # schedule
        log.info("Scheduling flat-fields...")
        await scheduler(Time.now())

        # log schedule
        log.info("Found schedule:")
        for sched in scheduler:
            log.info("- %s", sched)

        # total exposure time in seconds
        exptime_done = 0

        # do flat fields
        item: SchedulerItem
        for item in scheduler:
            # do flat fields
            log.info("Performing flat-fields in %s %dx%d...", item.filter_name, *item.binning)

            async with self.comm.proxy(self.flatfield, IBinning) as flatfield:
                if flatfield:
                    await flatfield.set_binning(*item.binning)
            async with self.comm.safe_proxy(self.flatfield, IFilters) as flatfield:
                if flatfield:
                    await flatfield.set_filter(item.filter_name)
            async with self.comm.proxy(self.flatfield, IFlatField) as flatfield:
                done, exp_time = await flatfield.flat_field(self.count)
            log.info("Finished flat-fields.")

            # increase exposure time
            exptime_done += int(exp_time)

        # finished
        log.info("Finished all scheduled flat-fields.")

    def estimate_duration(self, data: TaskData | None = None, time: Time | None = None) -> float:
        """Estimate duration of the sky flats.

        The actual schedule depends on sky conditions that can only be evaluated at runtime,
        so this returns the configured timespan as a conservative upper bound.
        """
        return self.timespan


__all__ = ["SkyFlatsScript"]
