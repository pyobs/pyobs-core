"""Tests for the commands on the control socket, with real pyobs processes (see
specs/plans/2026-12-03-module-control-socket.md)."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from pyobs.cli import pyobsd
from pyobs.cli.pyobsd import PidFileDaemon
from pyobs.utils.control import request

MODULES = """
import asyncio
import ctypes
import os
import time
from pyobs.modules import Module

async def wait_for_weather(password):
    await asyncio.sleep(60)

class Waiting(Module):
    async def open(self):
        await super().open()
        self.task = asyncio.create_task(self.observe(), name="observe")

    async def observe(self):
        await wait_for_weather("secret")

class HoldingGil(Module):
    async def main(self):
        await asyncio.sleep(2)
        ctypes.PyDLL(None).read(os.pipe()[0], ctypes.create_string_buffer(1), 1)

class Blocking(Module):
    async def main(self):
        time.sleep(60)

class Publishing(Module):
    async def open(self):
        await super().open()
        from pyobs.interfaces import IMotion, MotionState
        from pyobs.utils.enums import MotionStatus

        await self.comm.set_state(IMotion, MotionState(status=MotionStatus.PARKED))
"""

Start = Callable[..., tuple["subprocess.Popen[bytes]", str]]


@pytest.fixture
def start(tmp_path: Path) -> Iterator[Start]:
    """Returns a function that starts pyobs with a config, and returns the process and its socket."""
    (tmp_path / "control_modules.py").write_text(MODULES)
    processes = []

    def _start(config: str, socket_name: str = "camera.sock") -> tuple[subprocess.Popen[bytes], str]:
        (tmp_path / "camera.yaml").write_text(config)
        path = str(tmp_path / socket_name)
        args = ["--stop-timeout", "0.5", "--iers-offline", "--control-socket", path, str(tmp_path / "camera.yaml")]
        process = subprocess.Popen(
            [sys.executable, "-m", "pyobs.cli.pyobs", *args], env={**os.environ, "PYTHONPATH": str(tmp_path)}
        )
        processes.append(process)
        return process, path

    yield _start
    for process in processes:
        process.kill()
        process.wait()


def wait_for(path: str, condition: Callable[[dict[str, Any]], bool]) -> dict[str, Any]:
    """Asks for the status until the condition is true."""
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        try:
            status = request(path, "status")
            if condition(status):
                return status
        except OSError:
            pass
        time.sleep(0.1)
    raise AssertionError("Condition not met in time.")


def ready(status: dict[str, Any]) -> bool:
    return bool(status["modules"]) and all(m["state"] == "ready" for m in status["modules"])


def test_status_and_stop(start: Start) -> None:
    process, path = start("class: pyobs.modules.Module\n")

    status = wait_for(path, ready)
    assert status["pid"] == process.pid
    assert status["modules"] == [{"name": "camera", "state": "ready", "error": "", "connected": None}]
    assert not status["stopping"]
    assert request(path, "nope")["ok"] is False

    assert request(path, "stop") == {"ok": True}
    assert process.wait(timeout=10) == 0
    assert not os.path.exists(path)


def test_multi_module(start: Start) -> None:
    sub_module = "{class: pyobs.modules.Module, comm: {class: pyobs.comm.dummy.DummyComm, name: %s}}"
    _, path = start(f"class: pyobs.modules.MultiModule\nmodules:\n  a: {sub_module % 'a'}\n  b: {sub_module % 'b'}\n")

    assert [m["name"] for m in wait_for(path, ready)["modules"]] == ["a", "b"]


def test_blocked_event_loop(start: Start) -> None:
    """The socket still answers, and stop ends the process, which SIGTERM alone does not."""
    process, path = start("class: control_modules.Blocking\n")

    wait_for(path, lambda status: status["loop_blocked"] > 1)
    process.terminate()
    time.sleep(0.5)
    assert request(path, "status")["stopping"] is False

    assert request(path, "stop") == {"ok": True}
    assert process.wait(timeout=10) == 1


def test_state(start: Start) -> None:
    """The last published state, also filtered, and a bad filter is refused."""
    _, path = start("class: control_modules.Publishing\n")
    wait_for(path, ready)

    [entry] = request(path, "state")["modules"]
    assert entry["name"] == "camera"
    assert "IModule" in entry["interfaces"]
    assert entry["states"]["IMotion"]["status"] == "parked"
    assert abs(entry["updated"]["IMotion"] - time.time()) < 60

    assert request(path, "state", interfaces=["IReady"])["modules"][0]["states"] == {}
    assert list(request(path, "state", interfaces=["IMotion"])["modules"][0]["states"]) == ["IMotion"]
    assert request(path, "state", interfaces="IMotion")["ok"] is False


def test_state_while_the_event_loop_is_blocked(start: Start) -> None:
    _, path = start("class: control_modules.Blocking\n")
    wait_for(path, lambda status: status["loop_blocked"] > 1)

    assert request(path, "state")["ok"] is True


def daemon(path: str) -> PidFileDaemon:
    """pyobsd with the directory of the socket as run path."""
    return PidFileDaemon(os.path.dirname(path), os.path.dirname(path), os.path.dirname(path))


def test_stacks(start: Start, capsys) -> None:
    process, path = start("class: control_modules.Waiting\n")
    wait_for(path, ready)

    daemon(path).stacks("camera")

    out = capsys.readouterr().out
    assert out.startswith("thread MainThread\n")
    # the whole chain of coroutines, not only the first one
    task = out.partition("task observe\n")[2].partition("\n\n")[0].splitlines()
    assert [line.split()[-1] for line in task] == ["Waiting.observe", "wait_for_weather", "sleep"]
    assert "secret" not in out

    request(path, "stop")
    process.wait(timeout=10)
    assert not os.path.exists(path.replace(".sock", ".stacks"))


def test_stacks_of_blocked_event_loop(start: Start, capsys) -> None:
    _, path = start("class: control_modules.Blocking\n")
    wait_for(path, lambda status: status["loop_blocked"] > 1)

    daemon(path).stacks("camera")

    main_thread = capsys.readouterr().out.partition("\n\n")[0]
    assert main_thread.endswith("Blocking.main")


def test_stacks_while_c_library_holds_gil(start: Start, capsys, monkeypatch) -> None:
    """No Python code runs, so the socket doesn't answer either."""
    process, path = start("class: control_modules.HoldingGil\n")
    wait_for(path, ready)
    time.sleep(3)
    monkeypatch.setattr(pyobsd, "_COMMAND_TIMEOUT", 0.5)

    daemon(path).stacks("camera")

    out = capsys.readouterr().out
    assert "camera doesn't answer" in out
    assert "in main" in out
    # the signal didn't end the blocking call, or main() would return and the module stop
    time.sleep(1)
    assert process.poll() is None


def test_log_level(start: Start, capsys) -> None:
    _, path = start("class: pyobs.modules.Module\n")
    wait_for(path, ready)

    daemon(path).log_level("camera", "debug", logger="pyobs", minutes=5)
    assert "Log level of pyobs in camera is debug for 5 min." in capsys.readouterr().out

    with pytest.raises(SystemExit):
        daemon(path).log_level("camera", "debug", logger="pybos")
    assert "Unknown logger 'pybos'" in capsys.readouterr().out


def test_module_not_running(tmp_path: Path, capsys) -> None:
    with pytest.raises(SystemExit):
        daemon(str(tmp_path / "camera.sock")).stacks("camera")
    assert "camera is not running" in capsys.readouterr().out


def test_runs_without_socket(start: Start) -> None:
    """A socket that can't be created must not keep the module from running."""
    process, _ = start("class: pyobs.modules.Module\n", socket_name="x" * 120)
    with pytest.raises(subprocess.TimeoutExpired):
        process.wait(timeout=6)
