from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from pyobs.interfaces import (
    CoolingState,
    HandoverDevice,
    HandoverDeviceStatus,
    HandoverState,
    HandoverStatus,
    ICooling,
    IExposure,
    IHandover,
    IModule,
    Interface,
    IRobotic,
    IRunning,
    IStartStop,
    ITemperatures,
)
from pyobs.modules import Module
from pyobs.utils import exceptions as exc
from pyobs.utils.enums import ExposureStatus, ModuleState
from pyobs.utils.time import Time
from pyobs.utils.webadmin import WebAdmin

if TYPE_CHECKING:
    from pyobs.robotic import Reservation, TaskArchive

log = logging.getLogger(__name__)

# seconds after which a reading does not count any more, drivers publish at least every few seconds
_MAX_READING_AGE = 120.0
# seconds to wait for a state that has not arrived yet
_STATE_TIMEOUT = 5.0
# seconds before a command is repeated that had no visible effect
_REPEAT_COMMAND = 60.0

# longest time between two checks, clients take a state older than a minute as unknown
_MAX_INTERVAL = 30.0


class _NotKnownError(Exception):
    """Something about a device that is needed to go on is not known."""


@dataclass
class _Device:
    module: str
    """Name of the module, as other modules know it."""
    process: str
    """Name of its config file, which is its name in web-admin."""
    admin: WebAdmin

    # remembered over a restart
    cold: bool = False
    """Whether the cooler was on when last seen."""
    setpoint: float | None = None
    """Setpoint to go back to."""
    temperature: float | None = None
    temperature_time: Time | None = None

    # time of the last command, to not repeat it all the time
    commanded: float | None = None


class Handover(Module, IHandover):
    """Takes modules out of service, so that their devices can be unplugged or used with other software, and brings
    them back.

    On the way out, every device has to be idle. Those with cooling are warmed up while the module still runs, so that
    the temperature stays visible, then all modules are stopped. The devices are only reported as safe to unplug while
    all modules are known to be stopped. A module that is started in the meantime, e.g. by a reboot, is stopped again.

    On the way back, which somebody has to ask for with take_back(), the modules are started and cooled down again,
    and then the robot is started, if there is one.

    Modules cannot be started and stopped via pyobs itself, so this needs a pyobs-web-admin on every host.
    """

    __module__ = "pyobs.modules.utils"

    def __init__(
        self,
        devices: list[str | dict[str, str]],
        hosts: dict[str, dict[str, str]],
        robot: str | None = None,
        tasks: TaskArchive | dict[str, Any] | None = None,
        temperature_tolerance: float = 1.0,
        interval: float = 10.0,
        **kwargs: Any,
    ):
        """Creates a new handover module.

        Args:
            devices: Modules to take out of service. Either just a name, or a dictionary with "module", "host" (one of
                hosts, can be left out if there is only one) and "process" (name of the config file, if it differs from
                the name of the module).
            hosts: Hosts the modules run on, by name, with "url" and "token" of their web-admin. The token can be
                limited to the actions status, start and stop of these modules.
            robot: Name of the module that observes on its own, e.g. the mastermind. Kept stopped while the devices are
                out of service, and started at the end of take_back().
            tasks: Task archive with reservations. For those with unplugged cameras, the devices are taken out of
                service at the start of the time to keep free. Without it, only hand_over() does that.
            temperature_tolerance: Difference to the setpoint in degC at which a device counts as cold.
            interval: Seconds between two checks, at most 30, since clients take a state older than a minute as unknown.
        """
        Module.__init__(self, **kwargs)

        admins = {name: WebAdmin(**host) for name, host in hosts.items()}
        self._devices = [self._create_device(d, admins) for d in devices]
        if not self._devices:
            raise ValueError("No devices given.")
        if not 0 < interval <= _MAX_INTERVAL:
            raise ValueError(f"The interval must not be longer than {_MAX_INTERVAL:.0f} seconds.")
        self._robot = robot
        self._temperature_tolerance = temperature_tolerance
        self._interval = interval
        self._task_archive: TaskArchive | None = None
        if tasks is not None:
            # needs pyobs-core[full], and must not keep the other modules in this package from being imported without it
            from pyobs.robotic import TaskArchive

            self._task_archive = self.add_child_object(tasks, TaskArchive)

        # what we are working towards, HandoverStatus.RELEASED or HandoverStatus.IN_SERVICE
        self._goal = HandoverStatus.IN_SERVICE
        # still on the way back, i.e. modules or robot may have to be started
        self._returning = False
        # reservation that the devices were released for last, so that they can be taken back before it ends
        self._reservation: str | None = None

        self._cache = f"/pyobs/modules/{self.name}/handover.yaml"
        self._saved: dict[str, Any] | None = None
        self._save_lock = asyncio.Lock()
        self._wake = asyncio.Event()
        self._robot_commanded: float | None = None
        self._logged: dict[str, tuple[Any, ...]] = {}

        self.add_background_task(self._run, True)

    @staticmethod
    def _create_device(config: str | dict[str, str], admins: dict[str, WebAdmin]) -> _Device:
        if isinstance(config, str):
            config = {"module": config}
        unknown = set(config) - {"module", "host", "process"}
        if unknown or "module" not in config:
            raise ValueError(f"Invalid device: {config}")
        module = config["module"]
        host = config.get("host", next(iter(admins)) if len(admins) == 1 else None)
        if host not in admins:
            raise ValueError(f"No or unknown host for device {module}.")
        return _Device(module=module, process=config.get("process", module), admin=admins[host])

    async def open(self) -> None:
        """Open module."""
        await self._load()
        await Module.open(self)
        await self._publish(self._status(), False, [])

    # commands ---------------------------------------------------------------------------------------------------------

    async def hand_over(self, **kwargs: Any) -> None:
        """Take the devices out of service. Returns at once, the state shows the progress."""
        if self._goal == HandoverStatus.RELEASED:
            return
        log.info("Taking devices out of service.")
        if not self._returning:
            # otherwise the devices may not have reached the last one yet
            for device in self._devices:
                device.setpoint = None
        await self._set_goal(HandoverStatus.RELEASED)

    async def take_back(self, **kwargs: Any) -> None:
        """Bring the devices back into service, and start the robot afterwards if there is one.

        Raises:
            GeneralError: If the devices are in service already.
        """
        if self._goal != HandoverStatus.RELEASED:
            raise exc.GeneralError("The devices are in service already.")
        log.info("Bringing devices back into service.")
        await self._set_goal(HandoverStatus.IN_SERVICE)

    async def _set_goal(self, goal: HandoverStatus) -> None:
        self._goal = goal
        self._returning = goal == HandoverStatus.IN_SERVICE
        self._robot_commanded = None
        for device in self._devices:
            device.commanded = None
        # nobody should go on seeing "safe" from before
        await self._publish(self._status(), False, [])
        await self._save()
        self._wake.set()

    # main loop --------------------------------------------------------------------------------------------------------

    async def _run(self) -> None:
        while True:
            self._wake.clear()
            try:
                await self._step()
            except Exception:
                log.exception("Could not check the devices.")
            try:
                await asyncio.wait_for(self._wake.wait(), self._interval)
            except TimeoutError:
                pass

    async def _step(self) -> None:
        """One check of everything, with whatever has to be done next."""
        await self._check_reservation()
        goal, returning = self._goal, self._returning

        # the robot first, so that it doesn't use the devices
        message = await self._stop_robot() if goal == HandoverStatus.RELEASED else None
        blocked = message is not None
        devices = await asyncio.gather(*[self._check_device(d, goal, returning, blocked) for d in self._devices])

        safe = goal == HandoverStatus.RELEASED and all(
            d.status in (HandoverDeviceStatus.STOPPED, HandoverDeviceStatus.DEACTIVATED) for d in devices
        )
        if returning and all(
            d.status in (HandoverDeviceStatus.READY, HandoverDeviceStatus.DEACTIVATED) for d in devices
        ):
            message = await self._start_robot()
            if message is None and (goal, returning) == (self._goal, self._returning):
                log.info("All devices are back in service.")
                self._returning = False

        await self._save()
        # changed while we were waiting for something? Then this is outdated, and the next step follows at once.
        if goal == self._goal:
            await self._publish(self._status(safe), safe, devices, message)

    def _status(self, safe: bool = False) -> HandoverStatus:
        if self._goal == HandoverStatus.RELEASED:
            return HandoverStatus.RELEASED if safe else HandoverStatus.RELEASING
        return HandoverStatus.RETURNING if self._returning else HandoverStatus.IN_SERVICE

    async def _publish(
        self, status: HandoverStatus, safe: bool, devices: list[HandoverDevice], message: str | None = None
    ) -> None:
        for d in devices:
            self._log_change(d.name, d.status, d.message)
        self._log_change("", status, message)
        upcoming = self._next_reservation()
        await self.comm.set_state(
            IHandover,
            HandoverState(
                status=status,
                safe=safe,
                devices=devices,
                message=message,
                next_start=upcoming.blocked_start if upcoming is not None else None,
            ),
        )

    def _log_change(self, name: str, status: HandoverStatus | HandoverDeviceStatus, message: str | None) -> None:
        if self._logged.get(name) == (status, message):
            return
        self._logged[name] = (status, message)
        bad = status in (HandoverDeviceStatus.UNKNOWN, HandoverDeviceStatus.STOPPED_COLD)
        log.log(
            logging.WARNING if bad else logging.INFO,
            "%s: %s%s",
            name or "Handover",
            status.value.replace("_", " "),
            f", {message}" if message else "",
        )

    # reservations -----------------------------------------------------------------------------------------------------

    def _reservations(self) -> list[Reservation]:
        reservations = self._task_archive.get_reservations() if self._task_archive is not None else None
        return [r for r in reservations or [] if r.cameras_unplugged]

    def _next_reservation(self) -> Reservation | None:
        now = Time.now()
        upcoming = [r for r in self._reservations() if r.blocked_start > now]
        return min(upcoming, key=lambda r: r.blocked_start.unix, default=None)

    async def _check_reservation(self) -> None:
        now = Time.now()
        for r in self._reservations():
            if r.is_blocked(now) and str(r.id) != self._reservation:
                self._reservation = str(r.id)
                if self._goal != HandoverStatus.RELEASED:
                    log.info("Devices will be unplugged for a reservation until %s UTC.", r.blocked_end.isot[:16])
                    await self.hand_over()

    # robot ------------------------------------------------------------------------------------------------------------

    async def _stop_robot(self) -> str | None:
        """Keep the robot stopped. Returns what we are waiting for, None if it does not observe."""
        if self._robot is None or self._robot not in self.comm.clients:
            return None
        try:
            async with self.comm.proxy(self._robot, IStartStop) as robot:
                running = await robot.wait_for_state(IRunning, timeout=_STATE_TIMEOUT)
                if running is None or running.running:
                    await robot.stop()
            if await self.comm.has_proxy(self._robot, IRobotic):
                async with self.comm.proxy(self._robot, IRobotic) as robot:
                    state = await robot.wait_for_state(IRobotic, timeout=_STATE_TIMEOUT)
                    if state is not None and state.current is not None:
                        return f"waiting for {self._robot} to finish {state.current.name}"
        except Exception as e:
            return f"could not stop {self._robot}: {e}"
        return None

    async def _start_robot(self) -> str | None:
        """Start the robot. Returns why that is not possible yet, None if it runs."""
        if self._robot is None:
            return None
        try:
            async with self.comm.proxy(self._robot, IStartStop) as robot:
                await robot.start()
        except Exception as e:
            # it refuses as long as e.g. a reservation has not ended or the telescope is in local mode
            return f"{self._robot} cannot be started yet: {e}"
        log.info("Started %s.", self._robot)
        return None

    # devices ----------------------------------------------------------------------------------------------------------

    async def _check_device(
        self, device: _Device, goal: HandoverStatus, returning: bool, blocked: bool
    ) -> HandoverDevice:
        """Find out what a device does and do the next step for it. Never raises."""
        message: str | None = None
        try:
            process = await self._process_status(device)
            if goal == HandoverStatus.RELEASED:
                status, message = await self._release(device, process, blocked)
            elif returning:
                status, message = await self._return(device, process)
            else:
                status, message = await self._watch(device, process)
        except Exception as e:
            status, message = HandoverDeviceStatus.UNKNOWN, str(e) or type(e).__name__
        return HandoverDevice(
            name=device.module,
            status=status,
            temperature=device.temperature,
            temperature_time=device.temperature_time,
            message=message,
        )

    async def _process_status(self, device: _Device) -> HandoverDeviceStatus:
        """RUNNING, STARTING, STOPPING, STOPPED or DEACTIVATED, as web-admin says.

        Raises:
            WebAdminError: If it can't be asked.
            _NotKnownError: If it doesn't know.
        """
        data = await device.admin.status(device.process)
        deactivated = data is None
        if data is None:
            data = await device.admin.status(f"_{device.process}")
        if data is None:
            raise _NotKnownError("web-admin knows no such module")

        status = data["status"]
        if status in ("running", "starting", "stopping"):
            return HandoverDeviceStatus(status)
        if data.get("restarting"):
            return HandoverDeviceStatus.STARTING
        if status == "stopped":
            return HandoverDeviceStatus.DEACTIVATED if deactivated else HandoverDeviceStatus.STOPPED
        # e.g. failed: may be started again at any time
        raise _NotKnownError(f"status of the module is {status}")

    async def _watch(self, device: _Device, process: HandoverDeviceStatus) -> tuple[HandoverDeviceStatus, str | None]:
        """Only look, the device is in service."""
        if process == HandoverDeviceStatus.RUNNING and device.module in self.comm.clients:
            await self._read_temperature(device, await self._interfaces_of(device))
        return process, None

    async def _release(
        self, device: _Device, process: HandoverDeviceStatus, blocked: bool
    ) -> tuple[HandoverDeviceStatus, str | None]:
        """Next step to take a device out of service."""
        if process in (HandoverDeviceStatus.STOPPED, HandoverDeviceStatus.DEACTIVATED):
            device.commanded = None
            if device.cold:
                return (
                    HandoverDeviceStatus.STOPPED_COLD,
                    "module ended before the device was warm, start it again to warm it up",
                )
            return process, None
        if process != HandoverDeviceStatus.RUNNING:
            return process, None

        if not self._is_ready(device):
            raise _NotKnownError("module runs, but is not ready or not connected")
        interfaces = await self._interfaces_of(device)
        await self._read_temperature(device, interfaces)
        cooling = await self._read_cooling(device, interfaces)
        if cooling is not None and cooling.enabled and not _is_warming_up(cooling):
            device.setpoint = cooling.target if cooling.ramping else cooling.setpoint
        if blocked:
            return HandoverDeviceStatus.BUSY, "robot is still observing"
        if await self._is_exposing(device, interfaces):
            return HandoverDeviceStatus.BUSY, "exposing"

        if cooling is not None and (cooling.enabled or cooling.ramping):
            if not _is_warming_up(cooling) and self._may_command(device):
                async with self.comm.proxy(device.module, ICooling) as proxy:
                    await proxy.set_cooling(False, cooling.setpoint if cooling.setpoint is not None else 0.0)
                device.commanded = time.monotonic()
            return HandoverDeviceStatus.WARMING_UP, None

        # save first: once the module is gone, nobody can tell whether it was warm
        await self._save()
        if self._goal == HandoverStatus.RELEASED:
            await device.admin.stop(device.process)
        return HandoverDeviceStatus.STOPPING, None

    async def _return(self, device: _Device, process: HandoverDeviceStatus) -> tuple[HandoverDeviceStatus, str | None]:
        """Next step to bring a device back into service."""
        if process == HandoverDeviceStatus.DEACTIVATED:
            return process, "module is deactivated and was not started"
        if process == HandoverDeviceStatus.STOPPED:
            if self._may_command(device) and self._goal == HandoverStatus.IN_SERVICE:
                await device.admin.start(device.process)
                device.commanded = time.monotonic()
            return HandoverDeviceStatus.STARTING, None
        if process != HandoverDeviceStatus.RUNNING:
            return process, None
        if not self._is_ready(device):
            return HandoverDeviceStatus.STARTING, None

        interfaces = await self._interfaces_of(device)
        await self._read_temperature(device, interfaces)
        cooling = await self._read_cooling(device, interfaces)
        if cooling is None:
            return HandoverDeviceStatus.READY, None

        if not cooling.enabled or _is_warming_up(cooling):
            if device.setpoint is None:
                # was not cooled before either
                return HandoverDeviceStatus.READY, None
            # modules usually cool down on their own after the start, give them time for that
            if self._may_command(device):
                async with self.comm.proxy(device.module, ICooling) as proxy:
                    await proxy.set_cooling(True, device.setpoint)
                device.commanded = time.monotonic()
            return HandoverDeviceStatus.COOLING_DOWN, None
        if cooling.ramping:
            return HandoverDeviceStatus.COOLING_DOWN, None
        if device.temperature is not None and cooling.setpoint is not None:
            if abs(device.temperature - cooling.setpoint) > self._temperature_tolerance:
                return HandoverDeviceStatus.COOLING_DOWN, None
        return HandoverDeviceStatus.READY, None

    @staticmethod
    def _may_command(device: _Device) -> bool:
        return device.commanded is None or time.monotonic() - device.commanded > _REPEAT_COMMAND

    # readings ---------------------------------------------------------------------------------------------------------

    def _is_ready(self, device: _Device) -> bool:
        if device.module not in self.comm.clients:
            return False
        state = self.comm.get_client_state(device.module)
        return state is None or state[0] == ModuleState.READY

    async def _interfaces_of(self, device: _Device) -> list[type[Interface]]:
        """Interfaces of the module.

        Raises:
            _NotKnownError: If they are not known. That must not look like a device without cooling.
        """
        interfaces = await self.comm.get_interfaces(device.module)
        if IModule not in interfaces:
            raise _NotKnownError("interfaces of the module are not known")
        return interfaces

    async def _is_exposing(self, device: _Device, interfaces: list[type[Interface]]) -> bool:
        if IExposure not in interfaces:
            return False
        async with self.comm.proxy(device.module, IExposure) as proxy:
            # only published on changes, so it can be old
            state = await proxy.wait_for_state(IExposure, timeout=_STATE_TIMEOUT)
        if state is None:
            raise _NotKnownError("not known whether it is exposing")
        return state.status not in (ExposureStatus.IDLE, ExposureStatus.ERROR)

    async def _read_cooling(self, device: _Device, interfaces: list[type[Interface]]) -> CoolingState | None:
        """State of the cooling, None if the device has none.

        Raises:
            _NotKnownError: If there is no recent state.
        """
        if ICooling not in interfaces:
            device.cold = False
            return None
        async with self.comm.proxy(device.module, ICooling) as proxy:
            state: CoolingState | None = await proxy.wait_for_state(
                ICooling, timeout=_STATE_TIMEOUT, max_age=_MAX_READING_AGE
            )
        if state is None:
            raise _NotKnownError("no recent reading of the cooling")
        device.cold = state.enabled or state.ramping
        return state

    async def _read_temperature(self, device: _Device, interfaces: list[type[Interface]]) -> None:
        """Remember the current temperature, if there is one. Only for display and for the way back."""
        if ITemperatures not in interfaces:
            return
        async with self.comm.proxy(device.module, ITemperatures) as proxy:
            state = await proxy.wait_for_state(ITemperatures, timeout=_STATE_TIMEOUT, max_age=_MAX_READING_AGE)
        if state is None or not state.readings:
            return
        reading = next((r for r in state.readings if r.name == "CCD"), state.readings[0])
        device.temperature, device.temperature_time = reading.value, state.time

    # storage ----------------------------------------------------------------------------------------------------------

    async def _load(self) -> None:
        """Go on where we were before a restart. If that is not known, nothing is started, stopped or called safe."""
        try:
            data = await self.vfs.read_yaml(self._cache)
        except (FileNotFoundError, IndexError):
            # IndexError: some VFS backends raise this for a missing file
            return
        except Exception:
            log.exception("Could not read %s, assuming that the devices are in service.", self._cache)
            return
        if not data:
            return
        self._goal = HandoverStatus.RELEASED if data.get("released") else HandoverStatus.IN_SERVICE
        self._returning = bool(data.get("returning"))
        self._reservation = data.get("reservation")
        for device in self._devices:
            stored = data.get("devices", {}).get(device.module, {})
            device.cold = bool(stored.get("cold"))
            device.setpoint = stored.get("setpoint")
            device.temperature = stored.get("temperature")
            at = stored.get("temperature_time")
            device.temperature_time = Time(at) if at else None
        if self._status() != HandoverStatus.IN_SERVICE:
            log.warning("Going on after a restart: %s.", self._status().value)

    async def _save(self) -> None:
        """Store everything that is needed after a restart, if it changed. Never raises."""
        async with self._save_lock:
            data = {
                "released": self._goal == HandoverStatus.RELEASED,
                "returning": self._returning,
                "reservation": self._reservation,
                "devices": {
                    d.module: {
                        "cold": d.cold,
                        "setpoint": d.setpoint,
                        "temperature": d.temperature,
                        "temperature_time": d.temperature_time.isot if d.temperature_time is not None else None,
                    }
                    for d in self._devices
                },
            }
            # in service, the readings change all the time and don't matter
            if data == self._saved or (self._saved is not None and _is_idle(data) and _is_idle(self._saved)):
                return
            try:
                await self.vfs.write_yaml(self._cache, data)
                self._saved = data
            except Exception:
                log.exception("Could not write %s, a restart would not go on from here.", self._cache)


def _is_idle(data: dict[str, Any]) -> bool:
    return not data["released"] and not data["returning"]


def _is_warming_up(state: CoolingState) -> bool:
    """Whether the setpoint is on its way up, to be switched off at the end."""
    return state.ramping and state.target is not None and (state.setpoint is None or state.target >= state.setpoint)


__all__ = ["Handover"]
