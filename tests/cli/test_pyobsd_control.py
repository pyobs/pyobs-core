"""Tests for what pyobsd does with a module's control socket (see specs/plans/2026-12-03-module-control-socket.md)."""

from __future__ import annotations

import json
import os
import socket
from pathlib import Path
from typing import Any

import pytest

from pyobs.cli import pyobsd
from pyobs.cli.pyobsd import PidFileDaemon
from pyobs.utils.control import ControlServer


@pytest.fixture
def daemon(tmp_path: Path) -> PidFileDaemon:
    """With one module, which "runs" as this process."""
    for name in ("config", "run"):
        (tmp_path / name).mkdir()
    (tmp_path / "config" / "camera.yaml").write_text("class: pyobs.modules.Module\n")
    (tmp_path / "run" / "camera.pid").write_text(f"{os.getpid()}\n")
    return PidFileDaemon(str(tmp_path / "config"), str(tmp_path / "run"), str(tmp_path / "log"))


def module(
    name: str = "camera", state: str = "ready", error: str = "", connected: bool | None = True
) -> dict[str, Any]:
    return {"name": name, "state": state, "error": error, "connected": connected}


@pytest.mark.parametrize(
    "modules,loop_blocked,expected",
    [
        ([module()], 0.0, ""),
        ([module(connected=None)], 0.0, ""),
        ([module(connected=False)], 0.0, "(not connected)"),
        ([module(state="error", error="no camera")], 0.0, "(error: no camera)"),
        ([module(state="starting")], 0.0, "(starting)"),
        ([module("a"), module("b", state="error")], 0.0, "(b error)"),
        ([module(state="error")], 40.0, "(event loop blocked for 40 s)"),
    ],
)
def test_status(daemon, capsys, modules, loop_blocked, expected) -> None:
    status = {"loop_blocked": loop_blocked, "modules": modules}
    server = ControlServer(daemon._control_socket("camera"), lambda request, uid: status)
    server.start()
    try:
        daemon.status()
        line = capsys.readouterr().out.splitlines()[-1]
        assert line.partition(" MB")[2].strip() == expected

        daemon.status(print_json=True)
        assert json.loads(capsys.readouterr().out)["camera"]["control"] == {"ok": True, **status}
    finally:
        server.close()


def test_status_without_socket(daemon, capsys) -> None:
    """E.g. a module started with an older pyobs-core."""
    daemon.status(print_json=True)
    entry = json.loads(capsys.readouterr().out)["camera"]
    assert entry["state"] == "running"
    assert entry["control"] is None


def test_status_no_answer(daemon, capsys, monkeypatch) -> None:
    monkeypatch.setattr(pyobsd, "_CONTROL_TIMEOUT", 0.1)
    with socket.socket(socket.AF_UNIX) as sock:
        sock.bind(daemon._control_socket("camera"))
        sock.listen()
        daemon.status()
    assert "(no answer)" in capsys.readouterr().out


def test_stop_also_uses_socket(daemon, mocker) -> None:
    kill = mocker.patch.object(pyobsd.os, "kill")
    requests: list[dict[str, Any]] = []
    server = ControlServer(daemon._control_socket("camera"), lambda request, uid: requests.append(request) or {})
    server.start()
    try:
        daemon.stop(["camera"], wait=False)
    finally:
        server.close()
    assert kill.call_args.args == (os.getpid(), pyobsd.signal.SIGTERM)
    assert requests == [{"command": "stop"}]
