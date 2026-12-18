"""Simulator for FlatFielder tests: fake clock, fake sun, mock camera.

The sky is described by a "true" optimal exposure time ``scale * exp(-A * (h + B))`` (h = sun altitude in degrees).
The camera returns ``bias + (target - bias) * exptime / optimal_exptime`` as median counts, clipped at saturation, so
an exposure of exactly the optimal time gives exactly the target count rate. The FlatFielder is configured with
``model_scale * exp(-A * (h + B))``, so ``model_scale != scale`` simulates a badly calibrated model.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import astropy.units as u
import numpy as np
import pytest
from astropy.io import fits
from astropy.time import TimeDelta

from pyobs.comm import Comm
from pyobs.images import Image
from pyobs.interfaces import WindowCapabilities
from pyobs.robotic.utils.skyflats import FlatFielder
from pyobs.utils import exceptions as exc
from pyobs.utils.enums import ImageType
from pyobs.utils.time import Time
from tests.helpers import make_proxy_cm

A = 0.9
B = 3.9
BASE = "2026-12-17T23:58:00"
SATURATION = 65535.0
READOUT = 2.0


class FakeClock:
    """Simulated time in seconds since BASE."""

    def __init__(self) -> None:
        self.t = 0.0
        self.base = Time(BASE, scale="utc")

    def advance(self, seconds: float) -> None:
        self.t += seconds

    def now(self) -> Time:
        return self.at(self.t)

    def at(self, t: float) -> Time:
        return Time(self.base + TimeDelta(t * u.second))


@dataclass
class Sky:
    """Sun altitude (linear in time) and true optimal exposure time."""

    h0: float
    rate: float  # degrees per second, negative at dusk, positive at dawn
    scale: float = 1.0
    # (t_start, t_end, brightness factor): sky is darker by that factor in between
    dip: tuple[float, float, float] | None = None

    def altitude(self, t: float) -> float:
        return self.h0 + self.rate * t

    def optimal_exptime(self, t: float) -> float:
        opt = self.scale * math.exp(-A * (self.altitude(t) + B))
        if self.dip is not None and self.dip[0] <= t <= self.dip[1]:
            opt /= self.dip[2]
        return opt


class FakeObserver:
    """Just enough of astroplan.Observer for FlatFielder."""

    def __init__(self, clock: FakeClock, sky: Sky) -> None:
        self._clock = clock
        self._sky = sky

    def sun_altaz(self, time: Time) -> Any:
        t = float((time - self._clock.base).to_value(u.second))
        return SimpleNamespace(alt=SimpleNamespace(degree=self._sky.altitude(t)))


@dataclass
class Frame:
    filename: str
    exptime: float
    image_type: ImageType | None
    broadcast: bool
    window: tuple[int, int, int, int] | None
    t_mid: float
    median: float


class SimCamera:
    """Camera that produces median counts from the sky model."""

    def __init__(self, clock: FakeClock, sky: Sky, target: float, bias: float = 100.0) -> None:
        self.clock = clock
        self.sky = sky
        self.target = target
        self.bias = bias
        self.exptime = 0.0
        self.image_type: ImageType | None = None
        self.window: tuple[int, int, int, int] | None = None
        self.binning: tuple[int, int] | None = None
        self.frames: list[Frame] = []
        # failure injection
        self.fail_on_frame: int | None = None  # raise GrabImageError when this many frames exist
        self.saturated = False  # always return a saturated frame
        self.dark = False  # always return a frame at bias level

    async def set_exposure_time(self, exptime: float, **kwargs: Any) -> None:
        self.exptime = exptime

    async def set_image_type(self, image_type: ImageType, **kwargs: Any) -> None:
        self.image_type = image_type

    async def set_binning(self, x: int, y: int, **kwargs: Any) -> None:
        self.binning = (x, y)

    async def set_window(self, left: int, top: int, width: int, height: int, **kwargs: Any) -> None:
        self.window = (left, top, width, height)

    def get_capabilities(self, interface: type) -> WindowCapabilities:
        return WindowCapabilities(0, 0, 4096, 4096)

    async def grab_data(self, broadcast: bool = True, **kwargs: Any) -> str:
        if self.fail_on_frame is not None and len(self.frames) >= self.fail_on_frame:
            raise exc.GrabImageError("simulated camera failure")
        t_mid = self.clock.t + self.exptime / 2.0
        if self.image_type == ImageType.BIAS or self.exptime == 0.0:
            median = self.bias
        elif self.dark:
            median = self.bias
        elif self.saturated:
            median = SATURATION
        else:
            signal = (self.target - self.bias) * self.exptime / self.sky.optimal_exptime(t_mid)
            median = min(SATURATION, round(self.bias + signal))
        self.clock.advance(self.exptime + READOUT)
        filename = f"frame{len(self.frames):04d}.fits"
        self.frames.append(Frame(filename, self.exptime, self.image_type, broadcast, self.window, t_mid, float(median)))
        return filename


@dataclass
class Sim:
    ff: FlatFielder
    clock: FakeClock
    sky: Sky
    camera: SimCamera
    callback: AsyncMock
    sleeps: list[float] = field(default_factory=list)
    read_none: bool = False

    @property
    def test_frames(self) -> list[Frame]:
        """Frames taken while testing (SKYFLAT, not broadcast)."""
        return [f for f in self.camera.frames if f.image_type == ImageType.SKYFLAT and not f.broadcast]

    @property
    def flat_frames(self) -> list[Frame]:
        """Frames taken while running (SKYFLAT, broadcast)."""
        return [f for f in self.camera.frames if f.image_type == ImageType.SKYFLAT and f.broadcast]

    async def run(self, count: int = 3, max_steps: int = 300) -> list[FlatFielder.State]:
        """Call the flat fielder until it is finished. Returns the state after every call."""
        states: list[FlatFielder.State] = []
        for _ in range(max_steps):
            state = await self.ff("telescope", "camera", count=count, binning=(1, 1))
            states.append(state)
            if state == FlatFielder.State.FINISHED:
                break
        return states


def make_sim(
    monkeypatch: pytest.MonkeyPatch,
    sky: Sky,
    model_scale: float = 1.0,
    target: float = 30000.0,
    **flatfielder_kwargs: Any,
) -> Sim:
    """Build a FlatFielder wired to a fake clock, sun and camera."""
    clock = FakeClock()
    camera = SimCamera(clock, sky, target)
    sleeps: list[float] = []

    # fake time: Time.now() and the 10 s sleeps in the flat fielder run on the fake clock
    monkeypatch.setattr(Time, "now", classmethod(lambda cls: clock.now()))

    async def fake_event_wait(evt: Any, timeout: float = 1.0) -> bool:
        if evt.is_set():
            return True
        sleeps.append(timeout)
        clock.advance(timeout)
        return False

    monkeypatch.setattr("pyobs.robotic.utils.skyflats.flatfielder.event_wait", fake_event_wait)

    # comm hands out the fake camera for every module name
    comm = MagicMock(spec=Comm)
    comm.has_proxy = AsyncMock(return_value=True)
    comm.proxy = MagicMock(side_effect=lambda *a, **k: make_proxy_cm(camera))
    comm.safe_proxy = MagicMock(side_effect=lambda *a, **k: make_proxy_cm(camera))

    callback = AsyncMock()
    kwargs: dict[str, Any] = {"min_exptime": 0.5, "max_exptime": 5.0, "test_frame": (0, 0, 100, 100)}
    kwargs.update(flatfielder_kwargs)
    ff = FlatFielder(
        functions=f"{model_scale}*exp(-{A}*(h+{B}))",
        target_count=target,
        callback=callback,
        observer=FakeObserver(clock, sky),
        comm=comm,
        **kwargs,
    )

    sim = Sim(ff, clock, sky, camera, callback, sleeps)

    async def read_image(filename: str) -> Image | None:
        if sim.read_none:
            return None
        frame = next(f for f in camera.frames if f.filename == filename)
        return Image(data=np.full((8, 8), frame.median, dtype=float), header=fits.Header())

    vfs = MagicMock()
    vfs.read_image = AsyncMock(side_effect=read_image)
    ff._vfs = vfs
    return sim
