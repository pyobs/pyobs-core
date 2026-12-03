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

from pyobs.utils.control import request

MODULES = """
import time
from pyobs.modules import Module

class Blocking(Module):
    async def main(self):
        time.sleep(60)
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


def test_runs_without_socket(start: Start) -> None:
    """A socket that can't be created must not keep the module from running."""
    process, _ = start("class: pyobs.modules.Module\n", socket_name="x" * 120)
    with pytest.raises(subprocess.TimeoutExpired):
        process.wait(timeout=6)
