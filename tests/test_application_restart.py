"""Tests for restarting a module in the same process, with real daemons in PID-file mode (see
specs/plans/2026-12-03-module-control-socket.md)."""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import psutil
import pytest

from pyobs.cli.pyobsd import PidFileDaemon
from pyobs.utils.control import request

MODULES = """
import asyncio
import os
import time
from pathlib import Path
from pyobs.modules import Module
from pyobs.modules.camera import DummyCamera

class ColdCamera(DummyCamera):
    # somebody changes its setpoint after the first start
    async def main(self):
        marker = Path(__file__).with_name("marker")
        if not marker.exists():
            marker.touch()
            await self.set_cooling(True, -30.0)
        await super().main()

    async def close(self):
        await super().close()
        await asyncio.sleep(2)

class Cooled(Module):
    async def open(self):
        await super().open()
        # like a device file that a C library opened
        os.set_inheritable(os.open(Path(__file__).with_name("device"), os.O_CREAT | os.O_RDWR), True)

    def get_restart_state(self):
        return {"setpoint": -10.0}

    async def restore_restart_state(self, state):
        Path(__file__).with_name("restored").write_text(str(state["setpoint"]))

class SlowClose(Module):
    async def close(self):
        await asyncio.sleep(2)
        await super().close()

class HangingClose(Module):
    async def close(self):
        time.sleep(60)

class Blocking(Module):
    async def main(self):
        time.sleep(60)

class Camera(Module):
    pass

class DynamicOption(Module):
    def __init__(self, **kwargs):
        kwargs.pop("speed")
        super().__init__(**kwargs)

class RestartsItself(Module):
    async def main(self):
        marker = Path(__file__).with_name("marker")
        if not marker.exists():
            marker.touch()
            await self.request_restart()
        await super().main()
"""


class Host:
    """A module "camera", run by pyobsd."""

    def __init__(self, path: Path):
        self.path = path
        self.socket = str(path / "camera.sock")
        self.daemon = PidFileDaemon(str(path), str(path), str(path), file_log=True, stop_timeout=0.5)
        # with "python -m pytest", it would take one that is installed on this host
        self.daemon._pyobs_exec = os.path.join(os.path.dirname(sys.executable), "pyobs")

    def start(self, config: str, condition: Callable[[dict[str, Any]], bool] = lambda s: s["ready"]) -> dict[str, Any]:
        self.configure(config)
        self.daemon.start(["camera"])
        return self.wait_for(condition)

    def configure(self, config: str) -> None:
        (self.path / "camera.yaml").write_text(config)

    def wait_for(self, condition: Callable[[dict[str, Any]], bool]) -> dict[str, Any]:
        """Asks for the status until the condition is true."""
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline:
            try:
                status = request(self.socket, "status")
                if condition(status):
                    return status
            except (OSError, ValueError):
                pass
            time.sleep(0.1)
        raise AssertionError("Condition not met in time.")


@pytest.fixture
def host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Host]:
    (tmp_path / "restart_modules.py").write_text(MODULES)
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    monkeypatch.setenv("PYOBS_IERS_OFFLINE", "1")
    host = Host(tmp_path)
    yield host
    pid = host.daemon._running_pid("camera")
    if pid is not None:
        psutil.Process(pid).kill()


def test_restart(host: Host) -> None:
    host.daemon._stop_timeout = 2  # a normal stop takes about 0.4 s, too close to the limit of the other tests
    before = host.start("class: restart_modules.Cooled\n")

    host.daemon.restart(["camera"])

    after = host.wait_for(lambda s: s["ready"])
    assert after["pid"] == before["pid"]
    assert after["start_time"] > before["start_time"]
    assert (host.path / "camera.pid").read_text().strip() == str(before["pid"])
    assert not (host.path / "camera.pid.stopping").exists()
    assert (host.path / "restored").read_text() == "-10.0"
    # only the file of the new program is open, not the one the old program left
    links = [os.readlink(f.path) for f in os.scandir(f"/proc/{after['pid']}/fd") if os.path.islink(f.path)]
    assert links.count(str(host.path / "device")) == 1

    # as usual afterwards, and another restart also works
    host.daemon.restart(["camera"])
    host.daemon.stop(["camera"])
    assert not (host.path / "camera.pid").exists()
    assert not psutil.pid_exists(after["pid"])


def test_error_in_config_is_refused(host: Host, capsys) -> None:
    before = host.start("class: pyobs.modules.Module\n")
    host.configure("class: pyobs.modules.Modul\n")

    with pytest.raises(SystemExit):
        host.daemon.restart(["camera"])

    assert "Not restarting: Error in" in capsys.readouterr().out
    assert host.wait_for(lambda s: s["ready"])["start_time"] == before["start_time"]


@pytest.mark.parametrize("option", ["speeed: 1", "comm: {class: pyobs.comm.dummy.DummyComm, name: camera, pasword: x}"])
def test_unknown_option_is_refused(host: Host, capsys, option: str) -> None:
    before = host.start("class: restart_modules.DynamicOption\nspeed: 1\n")
    host.configure(f"class: restart_modules.DynamicOption\nspeed: 1\n{option}\n")

    with pytest.raises(SystemExit):
        host.daemon.restart(["camera"])

    assert "has no option" in capsys.readouterr().out
    assert host.wait_for(lambda s: s["ready"])["start_time"] == before["start_time"]


def test_option_not_listed_by_the_constructor(host: Host) -> None:
    """The running module shows that the option is fine."""
    host.start("class: restart_modules.DynamicOption\nspeed: 1\n")
    host.configure("class: restart_modules.DynamicOption\nspeed: 2\nlabel: new\n")
    host.daemon.restart(["camera"])


def test_package_update(host: Host, capsys) -> None:
    """The running process still has the old code loaded, so it must not decide whether the new code works."""
    before = host.start("class: restart_modules.Camera\n")
    code = host.path / "restart_modules.py"

    code.write_text(MODULES + "import missing_package\n")
    with pytest.raises(SystemExit):
        host.daemon.restart(["camera"])
    assert "No module named 'missing_package'" in capsys.readouterr().out
    assert host.wait_for(lambda s: s["ready"])["start_time"] == before["start_time"]

    code.write_text(MODULES + "class NewCamera(Camera):\n    pass\n")
    host.configure("class: restart_modules.NewCamera\n")
    host.daemon.restart(["camera"])
    assert "Creating module from class NewCamera" in (host.path / "camera.log").read_text()


def test_stop_during_restart_wins(host: Host) -> None:
    pid = host.start("class: restart_modules.SlowClose\n")["pid"]
    assert request(host.socket, "restart", timeout=30) == {"ok": True}
    host.wait_for(lambda s: s["restarting"])

    # more time than stop_timeout, so that pyobsd doesn't kill it
    host.daemon._stop_timeout = 10
    host.daemon.stop(["camera"])

    assert not psutil.pid_exists(pid)
    assert "Restarting..." not in (host.path / "camera.log").read_text()


@pytest.mark.parametrize("module", ["HangingClose", "Blocking"])
def test_restart_although_shutdown_hangs(host: Host, module: str) -> None:
    started = (lambda s: s["ready"]) if module == "HangingClose" else (lambda s: s["loop_blocked"] > 1)
    before = host.start(f"class: restart_modules.{module}\n", started)

    assert request(host.socket, "restart", timeout=30) == {"ok": True}

    after = host.wait_for(lambda s: s["start_time"] > before["start_time"])
    assert after["pid"] == before["pid"]
    # with the module name
    assert "[ERROR] (camera) shutdown.py" in (host.path / "camera.log").read_text()


def test_module_restarts_itself(host: Host) -> None:
    """Also from inside a MultiModule."""
    module = "{class: restart_modules.RestartsItself, comm: {class: pyobs.comm.dummy.DummyComm, name: a}}"
    host.configure(f"class: pyobs.modules.MultiModule\nmodules:\n  a: {module}\n")
    host.daemon.start(["camera"])

    status = host.wait_for(lambda s: s["ready"] and (host.path / "camera.log").read_text().count("Restarting...") == 1)
    assert status["modules"][0]["state"] == "ready"


# 30 degC at 600 degC/min take about 3 s
COLD_CAMERA = "class: restart_modules.ColdCamera\ncooling_rate_warm: 600\ncooling_rate_cool: 600\n"


def test_camera_stays_cold(host: Host) -> None:
    host.start(COLD_CAMERA)
    log = host.path / "camera.log"
    host.wait_for(lambda s: "setpoint of -30.00" in log.read_text())

    host.daemon.restart(["camera"])
    assert "Warming up" not in log.read_text()
    assert "the camera stays cold" in log.read_text()
    # the old target, not the one from the config
    assert log.read_text().rpartition("Enabling cooling with a setpoint of ")[2].startswith("-30.00")

    host.daemon.restart(["camera"], warmup=True)
    assert "Warming up" in log.read_text()


def test_stop_after_camera_closed_cold(host: Host) -> None:
    """Nobody would warm up the camera, so the new process has to."""
    pid = host.start(COLD_CAMERA)["pid"]
    log = host.path / "camera.log"
    assert request(host.socket, "restart", timeout=30) == {"ok": True}
    host.wait_for(lambda s: "the camera stays cold" in log.read_text())

    host.daemon.stop(["camera"])

    assert not psutil.pid_exists(pid)
    after = log.read_text().partition("Restarting...")[2]
    assert "opening it first to warm it up" in after
    assert "Warm-up done" in after
