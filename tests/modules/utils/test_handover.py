"""Handover, with real dummy cameras on a local network and a web-admin that opens and closes them.

Two setups: a telescope with everything (two cameras on two hosts, one of them cooled, a robot, reservations), and one
with a single uncooled camera and nothing else.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import astropy.units as u
import pytest
import pytest_asyncio
from aiohttp import web
from aiohttp.test_utils import TestServer

from pyobs.comm.local import LocalComm, LocalNetwork
from pyobs.events import ModuleClosedEvent
from pyobs.interfaces import (
    HandoverDeviceStatus,
    HandoverState,
    HandoverStatus,
    IExposure,
    IHandover,
    IRobotic,
    ITemperatures,
    RoboticState,
    RoboticTask,
    SensorReading,
    TemperaturesState,
)
from pyobs.interfaces.IExposure import ExposureState
from pyobs.interfaces.IRunning import IRunning, RunningState
from pyobs.modules import Module
from pyobs.modules.camera import BaseCamera, DummyCamera
from pyobs.modules.utils import Handover
from pyobs.robotic import Reservation, TaskArchive
from pyobs.utils import exceptions as exc
from pyobs.utils.enums import ExposureStatus
from pyobs.utils.time import Time
from pyobs.vfs import VirtualFileSystem

D = HandoverDeviceStatus


class UncooledCamera(BaseCamera):
    """No ICooling and no ITemperatures."""

    __module__ = "tests"

    async def _expose(self, *args: Any, **kwargs: Any) -> Any:
        raise NotImplementedError


class Robot(Module, IRobotic):
    __module__ = "tests"
    refuse: str | None = None
    calls: list[str]

    async def open(self) -> None:
        self.calls = []
        await Module.open(self)
        await self.comm.set_state(IRunning, RunningState(running=True))
        await self.set_task(None)

    async def set_task(self, name: str | None) -> None:
        task = RoboticTask(id=1, name=name) if name is not None else None
        await self.comm.set_state(IRobotic, RoboticState(current=task))

    async def start(self, **kwargs: Any) -> None:
        if self.refuse is not None:
            raise exc.GeneralError(self.refuse)
        self.calls.append("start")
        await self.comm.set_state(IRunning, RunningState(running=True))

    async def stop(self, **kwargs: Any) -> None:
        self.calls.append("stop")
        await self.comm.set_state(IRunning, RunningState(running=False))


class Host:
    """A computer with a web-admin and some modules."""

    def __init__(self, factories: dict[str, Callable[[], Module]]):
        self.factories = factories
        self.modules: dict[str, Module] = {}
        self.requests: list[str] = []
        self.override: dict[str, Any] | None = None
        self.http_status = 200
        app = web.Application()
        app.router.add_route("*", "/api/modules/{name}/{action}/", self.handle)
        self.server = TestServer(app)

    @property
    def config(self) -> dict[str, str]:
        return {"url": str(self.server.make_url("/")), "token": "secret"}

    async def start(self, name: str) -> None:
        self.modules[name] = self.factories[name]()
        await self.modules[name].startup()

    async def stop(self, name: str) -> None:
        module = self.modules.pop(name)
        await module.close()
        LocalNetwork()._clients.pop(name, None)
        # XmppComm notices that by itself
        for client in LocalNetwork().get_clients():
            await client._client_disconnected(ModuleClosedEvent(), name)

    async def handle(self, request: web.Request) -> web.Response:
        assert request.headers["X-Hub-Token"] == "secret"
        name, action = request.match_info["name"], request.match_info["action"]
        assert request.method == ("GET" if action == "status" else "POST")
        if self.http_status != 200:
            return web.Response(status=self.http_status, headers={"Location": "/login/"})
        if name not in self.factories:
            return web.Response(status=404)
        if action == "status":
            status = "running" if name in self.modules else "stopped"
            return web.json_response({"status": status, "restarting": False, **(self.override or {})})
        self.requests.append(f"{action} {name}")
        await (self.start(name) if action == "start" else self.stop(name))
        return web.json_response({"success": True, "output": ""})


def camera(name: str, **kwargs: Any) -> Callable[[], Module]:
    def create() -> Module:
        return DummyCamera(comm=LocalComm(name), **kwargs)

    return create


def uncooled(name: str) -> Callable[[], Module]:
    return lambda: UncooledCamera(comm=LocalComm(name))


@pytest.fixture(autouse=True)
def clean_network() -> Any:
    LocalNetwork()._clients.clear()
    yield
    LocalNetwork()._clients.clear()


class Site:
    def __init__(self, root: str) -> None:
        self.hosts: dict[str, Host] = {}
        self.vfs = VirtualFileSystem(roots={"pyobs": {"class": "pyobs.vfs.LocalFile", "root": root}})
        self.kwargs: dict[str, Any] = {}
        self.robot: Robot | None = None
        self.reservations: list[Reservation] | None = []
        self.handover: Handover
        self.modules: list[Module] = []

    async def add_host(self, name: str, factories: dict[str, Callable[[], Module]]) -> Host:
        host = self.hosts[name] = Host(factories)
        await host.server.start_server()
        for module in factories:
            if not module.startswith("_"):
                await host.start(module)
        return host

    async def add_robot(self) -> Robot:
        self.robot = Robot(comm=LocalComm("robot"))
        await self.robot.startup()
        return self.robot

    def create(self, **kwargs: Any) -> Handover:
        """New process of the handover module, without its loop."""
        if kwargs:
            self.kwargs = kwargs
        if self.kwargs.pop("with_reservations", False):
            archive = AsyncMock(spec=TaskArchive)
            archive.get_reservations = MagicMock(side_effect=lambda: self.reservations)
            self.kwargs["tasks"] = archive
        LocalNetwork()._clients.pop("handover", None)
        self.handover = Handover(
            comm=LocalComm("handover"),
            vfs=self.vfs,
            hosts={n: h.config for n, h in self.hosts.items()},
            **self.kwargs,
        )
        return self.handover

    @property
    def state(self) -> HandoverState:
        state = self.handover.comm.get_own_state(IHandover)
        assert isinstance(state, HandoverState)
        return state

    async def step(self, n: int = 1) -> HandoverState:
        for _ in range(n):
            await self.handover._step()
        return self.state

    def device(self, name: str) -> Any:
        return next(d for d in self.state.devices if d.name == name)


@pytest_asyncio.fixture
async def site(mocker: Any, tmp_path: Any) -> AsyncIterator[Site]:
    mocker.patch("pyobs.modules.utils.handover._STATE_TIMEOUT", 0.2)
    s = Site(str(tmp_path))
    yield s
    for host in s.hosts.values():
        for name in list(host.modules):
            await host.stop(name)
        await host.server.close()


async def full_site(site: Site, **camera_kwargs: Any) -> Robot:
    """Like the large telescopes: two hosts, a cooled and an uncooled camera, a robot and reservations."""
    await site.add_host("a", {"cooled": camera("cooled", **camera_kwargs)})
    await site.add_host("b", {"plain": uncooled("plain")})
    robot = await site.add_robot()
    site.create(
        devices=[{"module": "cooled", "host": "a"}, {"module": "plain", "host": "b"}],
        robot="robot",
        with_reservations=True,
    )
    await site.handover._load()
    return robot


async def small_site(site: Site) -> Host:
    """One uncooled camera, no robot, no reservations."""
    host = await site.add_host("pc", {"cam": uncooled("cam")})
    site.create(devices=["cam"])
    return host


def cam(site: Site) -> DummyCamera:
    module = site.hosts["a"].modules["cooled"]
    assert isinstance(module, DummyCamera)
    return module


def set_ccd(site: Site, temperature: float) -> None:
    c = cam(site)
    c._cooling = c._cooling._replace(temperatures={"CCD": temperature, "Back": 20.0})


def reservation(start: float, end: float, unplugged: bool = True, id: int = 1) -> Reservation:
    now = Time.now()
    return Reservation(
        id=id,
        start=now + start * u.minute,
        end=now + end * u.minute,
        blocked_start=now + (start - (45 if unplugged else 0)) * u.minute,
        blocked_end=now + end * u.minute,
        cameras_unplugged=unplugged,
    )


# ── the small telescope ──────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_small_site_full_cycle(site: Site) -> None:
    host = await small_site(site)
    state = await site.step()
    assert (state.status, state.safe, state.next_start) == (HandoverStatus.IN_SERVICE, False, None)
    assert host.requests == []

    await site.handover.hand_over()
    assert site.state.status == HandoverStatus.RELEASING
    state = await site.step()
    assert not state.safe and host.requests == ["stop cam"]
    state = await site.step()
    assert (state.status, state.safe) == (HandoverStatus.RELEASED, True)
    assert site.device("cam").temperature is None

    await site.handover.take_back()
    assert not site.state.safe
    await site.step(2)
    assert site.state.status == HandoverStatus.IN_SERVICE
    assert host.requests == ["stop cam", "start cam"]
    # nothing more happens
    await site.step(3)
    assert host.requests == ["stop cam", "start cam"]


# ── the large telescope ──────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_full_cycle(site: Site) -> None:
    robot = await full_site(site, cooling_rate_warm=600.0)
    set_ccd(site, -10.0)
    setpoint = cam(site)._cooling.set_point
    await site.handover.hand_over()
    state = await site.step()
    assert robot.calls == ["stop"]
    assert site.device("cooled").status == D.WARMING_UP
    assert site.device("cooled").temperature < 5.0
    # the uncooled one does not wait for the other, but nothing is safe yet
    assert site.hosts["b"].requests == ["stop plain"]
    assert not state.safe

    async with asyncio.timeout(20):
        while not (await site.step()).safe:
            await asyncio.sleep(0.1)
    assert site.hosts["a"].requests == ["stop cooled"]
    assert site.device("cooled").temperature is not None
    assert site.device("cooled").temperature_time is not None
    assert robot.calls == ["stop"]

    await site.handover.take_back()
    await site.step(2)
    assert site.state.status == HandoverStatus.RETURNING
    assert site.device("cooled").status == D.COOLING_DOWN
    assert site.device("plain").status == D.READY
    assert robot.calls == ["stop"]

    assert setpoint is not None
    set_ccd(site, setpoint + 0.5)
    async with asyncio.timeout(20):
        while site.state.status != HandoverStatus.IN_SERVICE:
            set_ccd(site, setpoint + 0.5)
            await cam(site)._set_cooling_hardware(True, setpoint)
            await cam(site).comm.set_state(
                ITemperatures, TemperaturesState(readings=[SensorReading("CCD", setpoint + 0.5)])
            )
            await site.step()
    assert robot.calls == ["stop", "start"]


@pytest.mark.asyncio
async def test_waits_for_robot_and_exposure(site: Site) -> None:
    robot = await full_site(site)
    await robot.set_task("a task")
    await site.handover.hand_over()
    state = await site.step()
    assert state.message == "waiting for robot to finish a task"
    assert {d.status for d in state.devices} == {D.BUSY}

    await robot.set_task(None)
    plain = site.hosts["b"].modules["plain"]
    await plain.comm.set_state(IExposure, ExposureState(status=ExposureStatus.EXPOSING, progress=10.0))
    await site.step(2)
    assert site.device("plain").status == D.BUSY
    assert site.hosts["b"].requests == []
    # the other one does not wait for it
    assert site.hosts["a"].requests == ["stop cooled"]

    await plain.comm.set_state(IExposure, ExposureState(status=ExposureStatus.IDLE, progress=0.0))
    await site.step(2)
    assert site.state.safe


@pytest.mark.asyncio
async def test_warm_up_is_not_commanded_again(site: Site, mocker: Any) -> None:
    """Every call would make the next step of the ramp come early."""
    # before the module is created, which looks up its methods then
    spy = mocker.spy(DummyCamera, "set_cooling")
    await full_site(site, cooling_rate_warm=0.1, cooling_warmup_on_close=False)

    def switched_off() -> int:
        return sum(1 for call in spy.call_args_list if False in call.args or call.kwargs.get("enabled") is False)

    await site.handover.hand_over()
    await site.step(4)
    assert switched_off() == 1
    # also not after a restart of the handover
    site.create()
    await site.handover._load()
    await site.step(2)
    assert switched_off() == 1
    assert site.device("cooled").status == D.WARMING_UP


@pytest.mark.asyncio
async def test_robot_that_restarts_is_stopped_again(site: Site) -> None:
    robot = await full_site(site)
    await site.handover.hand_over()
    await site.step(3)
    assert site.state.safe
    await robot.comm.set_state(IRunning, RunningState(running=True))
    await site.step()
    assert robot.calls == ["stop", "stop"]


# ── reservations ─────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_reservation_releases_once(site: Site) -> None:
    robot = await full_site(site)
    site.reservations = [reservation(60, 120)]
    state = await site.step()
    assert state.status == HandoverStatus.IN_SERVICE
    assert state.next_start is not None
    assert state.next_start.unix == pytest.approx(site.reservations[0].blocked_start.unix)

    site.reservations = [reservation(30, 90)]
    await site.step(3)
    assert site.state.safe

    # taken back before the end: devices return, the robot refuses until the reservation is over
    robot.refuse = "reserved"
    await site.handover.take_back()
    await site.step(3)
    assert site.state.status == HandoverStatus.RETURNING
    assert site.hosts["b"].requests == ["stop plain", "start plain"]

    # a new one counts again
    site.reservations = [reservation(10, 90, id=2)]
    await site.step()
    assert site.state.status == HandoverStatus.RELEASING


@pytest.mark.asyncio
async def test_reservation_that_ends_does_not_bring_devices_back(site: Site) -> None:
    await full_site(site)
    site.reservations = [reservation(0, 90)]
    await site.step(3)
    site.reservations = []
    await site.step(2)
    assert site.state.safe


@pytest.mark.asyncio
async def test_other_reservations_are_ignored(site: Site) -> None:
    await full_site(site)
    for reservations in (None, [], [reservation(-10, 60, unplugged=False)]):
        site.reservations = reservations
        state = await site.step()
        assert (state.status, state.next_start) == (HandoverStatus.IN_SERVICE, None)


@pytest.mark.asyncio
async def test_robot_refuses_to_start(site: Site) -> None:
    host = await site.add_host("pc", {"cam": uncooled("cam")})
    robot = await site.add_robot()
    site.create(devices=["cam"], robot="robot")
    await site.handover.hand_over()
    await site.step(2)
    robot.refuse = "telescope is in local mode"
    await site.handover.take_back()
    await site.step(3)
    assert site.state.status == HandoverStatus.RETURNING
    assert "telescope is in local mode" in (site.state.message or "")
    robot.refuse = None
    await site.step()
    assert site.state.status == HandoverStatus.IN_SERVICE
    assert robot.calls == ["stop", "start"]
    assert host.requests == ["stop cam", "start cam"]


# ── never safe by mistake ────────────────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize("http_status", [302, 401, 403, 500])
async def test_not_safe_if_web_admin_refuses(site: Site, http_status: int) -> None:
    host = await small_site(site)
    await site.handover.hand_over()
    await site.step(2)
    assert site.state.safe
    host.http_status = http_status
    await site.step()
    assert not site.state.safe
    assert site.device("cam").status == D.UNKNOWN


@pytest.mark.asyncio
async def test_not_safe_if_web_admin_is_gone(site: Site) -> None:
    host = await small_site(site)
    await site.handover.hand_over()
    await site.step(2)
    await host.server.close()
    await site.step()
    assert not site.state.safe
    assert "not reachable" in site.device("cam").message


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "answer",
    [{"status": "failed"}, {"status": "unknown"}, {"restarting": True}, {"status": None}, {"status": "stopping"}],
)
async def test_not_safe_unless_clearly_stopped(site: Site, answer: dict[str, Any]) -> None:
    host = await small_site(site)
    await site.handover.hand_over()
    await site.step(2)
    assert site.state.safe
    host.override = answer
    await site.step()
    assert not site.state.safe


@pytest.mark.asyncio
async def test_module_started_again_is_stopped_again(site: Site) -> None:
    host = await small_site(site)
    await site.handover.hand_over()
    await site.step(2)
    await host.start("cam")
    await site.step()
    assert not site.state.safe
    await site.step()
    assert site.state.safe
    assert host.requests == ["stop cam", "stop cam"]


@pytest.mark.asyncio
async def test_module_that_dies_cold(site: Site) -> None:
    await full_site(site, cooling_rate_warm=0.1, cooling_warmup_on_close=False)
    await site.handover.hand_over()
    await site.step()
    await site.hosts["a"].stop("cooled")
    await site.step()
    assert site.device("cooled").status == D.STOPPED_COLD
    # also remembered over a restart
    site.create()
    await site.handover._load()
    await site.step()
    assert site.device("cooled").status == D.STOPPED_COLD
    assert not site.state.safe
    # started again, it warms up
    await site.hosts["a"].start("cooled")
    await site.step()
    assert site.device("cooled").status == D.WARMING_UP


@pytest.mark.asyncio
async def test_no_recent_cooling_state(site: Site, mocker: Any) -> None:
    await full_site(site)
    mocker.patch("pyobs.modules.utils.handover._MAX_READING_AGE", -1.0)
    await site.handover.hand_over()
    await site.step(2)
    assert site.device("cooled").status == D.UNKNOWN
    assert site.hosts["a"].requests == []


@pytest.mark.asyncio
async def test_unknown_interfaces_do_not_look_like_no_cooling(site: Site, mocker: Any) -> None:
    await full_site(site)
    mocker.patch.object(site.handover.comm, "get_interfaces", AsyncMock(return_value=[]))
    await site.handover.hand_over()
    await site.step(2)
    assert site.device("cooled").status == D.UNKNOWN
    assert site.hosts["a"].requests == []


@pytest.mark.asyncio
async def test_running_but_not_connected(site: Site) -> None:
    host = await small_site(site)
    LocalNetwork()._clients.pop("cam")
    await site.handover.hand_over()
    await site.step()
    assert site.device("cam").status == D.UNKNOWN
    assert host.requests == []


@pytest.mark.asyncio
async def test_unknown_module(site: Site) -> None:
    await site.add_host("pc", {})
    site.create(devices=["cam"])
    await site.handover.hand_over()
    await site.step()
    assert not site.state.safe
    assert "no such module" in site.device("cam").message


# ── other ────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_deactivated_module(site: Site) -> None:
    host = await site.add_host("pc", {"_cam": uncooled("cam")})
    site.create(devices=["cam"])
    await site.handover.hand_over()
    await site.step()
    assert site.state.safe
    await site.handover.take_back()
    await site.step()
    assert site.state.status == HandoverStatus.IN_SERVICE
    assert host.requests == []


@pytest.mark.asyncio
async def test_goes_on_after_restart(site: Site) -> None:
    host = await small_site(site)
    await site.handover.hand_over()
    await site.step(2)
    site.create()
    await site.handover._load()
    await site.step()
    assert site.state.safe

    await site.handover.take_back()
    site.create()
    await site.handover._load()
    await site.step(2)
    assert site.state.status == HandoverStatus.IN_SERVICE
    assert host.requests == ["stop cam", "start cam"]


@pytest.mark.asyncio
async def test_take_back_during_a_check_is_never_overwritten(site: Site, mocker: Any) -> None:
    await small_site(site)
    handover = site.handover
    await handover.hand_over()
    await site.step(2)
    original: Callable[..., Awaitable[Any]] = handover._check_device

    async def slow(*args: Any) -> Any:
        result = await original(*args)
        await handover.take_back()
        return result

    mocker.patch.object(handover, "_check_device", slow)
    await handover._step()
    assert not site.state.safe
    assert site.state.status == HandoverStatus.RETURNING


@pytest.mark.asyncio
async def test_take_back_in_service(site: Site) -> None:
    await small_site(site)
    with pytest.raises(exc.GeneralError):
        await site.handover.take_back()


@pytest.mark.asyncio
async def test_real_loop(site: Site) -> None:
    await small_site(site)
    await site.handover.startup()
    async with asyncio.timeout(5):
        while not site.state.devices:
            await asyncio.sleep(0.01)
        site.handover._interval = 0.05
        await site.handover.comm.execute("handover", "hand_over", {})
        while not site.state.safe:
            await asyncio.sleep(0.01)
    await site.handover.close()


def test_invalid_config() -> None:
    hosts = {"a": {"url": "http://a", "token": "t"}, "b": {"url": "http://b", "token": "t"}}
    for devices in ([], ["cam"], [{"host": "a"}], [{"module": "cam", "host": "c"}], [{"module": "cam", "hots": "a"}]):
        with pytest.raises(ValueError):
            Handover(comm=LocalComm("handover"), devices=devices, hosts=hosts)
