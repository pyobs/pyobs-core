"""Tests for the control socket (see specs/plans/2026-12-03-module-control-socket.md)."""

from __future__ import annotations

import os
import socket
import stat
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from pyobs.utils.control import ControlServer, request


def handler(request: dict[str, Any], uid: int | None) -> dict[str, Any]:
    match request["command"]:
        case "echo":
            return {"request": request, "uid": uid}
        case "slow":
            time.sleep(1)
            return {}
        case _:
            raise ValueError("no such command")


@pytest.fixture
def path(tmp_path: Path) -> str:
    return str(tmp_path / "camera.sock")


@pytest.fixture
def server(path: str) -> Iterator[ControlServer]:
    server = ControlServer(path, handler)
    server.start()
    yield server
    server.close()


def test_request(server: ControlServer, path: str) -> None:
    reply = request(path, "echo", level="debug")
    assert reply == {"ok": True, "request": {"command": "echo", "level": "debug"}, "uid": os.getuid()}


def test_error(server: ControlServer, path: str) -> None:
    assert request(path, "nope") == {"ok": False, "error": "no such command"}


@pytest.mark.parametrize("data", [b"garbage\n", b"[1]\n"])
def test_invalid_request(server: ControlServer, path: str, data: bytes) -> None:
    with socket.socket(socket.AF_UNIX) as sock:
        sock.connect(path)
        sock.sendall(data)
        assert b'"ok": false' in sock.recv(4096)
    assert request(path, "echo")["ok"]


def test_slow_request_does_not_block_others(server: ControlServer, path: str) -> None:
    with pytest.raises(TimeoutError):
        request(path, "slow", timeout=0.1)
    assert request(path, "echo", timeout=0.5)["ok"]


def test_permissions(server: ControlServer, path: str) -> None:
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o660


def test_close(path: str) -> None:
    server = ControlServer(path, handler)
    server.start()
    server.close()
    server.close()
    assert not os.path.exists(path)
    with pytest.raises(FileNotFoundError):
        request(path, "echo")


def test_stale_socket_is_replaced(path: str) -> None:
    """A killed process leaves its socket behind."""
    with socket.socket(socket.AF_UNIX) as sock:
        sock.bind(path)
    server = ControlServer(path, handler)
    server.start()
    assert request(path, "echo")["ok"]
    server.close()


def test_socket_in_use(server: ControlServer, path: str) -> None:
    with pytest.raises(FileExistsError):
        ControlServer(path, handler).start()
    assert request(path, "echo")["ok"]


def test_other_file_is_kept(path: str) -> None:
    Path(path).write_text("important")
    with pytest.raises(FileExistsError):
        ControlServer(path, handler).start()
    assert Path(path).read_text() == "important"


def test_path_too_long(tmp_path: Path) -> None:
    with pytest.raises(OSError):
        ControlServer(str(tmp_path / ("x" * 120)), handler).start()
