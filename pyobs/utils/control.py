"""Control socket of a pyobs process: a Unix socket next to the PID file, for pyobsd.

One JSON object per line as request (``{"command": "status"}``), one as reply (``{"ok": true, ...}`` or
``{"ok": false, "error": "..."}``), then the connection is closed. The server runs in its own threads, so it also
answers while the event loop is blocked. The commands are in :class:`~pyobs.application.Application`. See
specs/plans/2026-12-03-module-control-socket.md.
"""

from __future__ import annotations

import contextvars
import json
import logging
import os
import socket
import stat
import struct
import threading
from collections.abc import Callable
from typing import Any

log = logging.getLogger(__name__)

SOCKET_SUFFIX = ".sock"
STACKS_SUFFIX = ".stacks"

# longest request and reply, and how long a client may take to send its request
_MAX_REQUEST = 65536
_MAX_REPLY = 16 * 1024 * 1024
_CLIENT_TIMEOUT = 5.0

# gets the request and the user ID of the client (None if unknown), returns the fields of the reply
RequestHandler = Callable[[dict[str, Any], int | None], dict[str, Any]]


class ControlServer:
    """Answers requests on a Unix socket, each one in its own thread."""

    def __init__(self, path: str, handler: RequestHandler):
        self._path = path
        self._handler = handler
        self._socket: socket.socket | None = None

    def start(self) -> None:
        """Creates the socket, only accessible for the user and group of this process, and starts answering.

        Raises:
            OSError: If the socket can't be created, e.g. because its path is too long or another process uses it.
        """
        _remove_stale(self._path)
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.bind(self._path)
            os.chmod(self._path, 0o660)
            sock.listen()
        except OSError:
            sock.close()
            raise
        self._socket = sock
        # threads start with an empty context, so pass ours on: it has the module name for the log
        context = contextvars.copy_context()
        threading.Thread(target=context.run, args=(self._serve, sock), name="pyobs-control", daemon=True).start()

    def close(self) -> None:
        """Stops answering and removes the socket."""
        if self._socket is None:
            return
        sock, self._socket = self._socket, None
        try:
            os.remove(self._path)
        except OSError:
            pass
        try:
            # wakes up accept(), which close() alone doesn't
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        sock.close()

    def _serve(self, sock: socket.socket) -> None:
        while True:
            try:
                connection, _ = sock.accept()
            except OSError:
                if self._socket is None:
                    return  # closed
                log.exception("Control socket failed, no longer answering.")
                return
            context = contextvars.copy_context()
            threading.Thread(
                target=context.run, args=(self._answer, connection), name="pyobs-control-request", daemon=True
            ).start()

    def _answer(self, connection: socket.socket) -> None:
        with connection:
            try:
                connection.settimeout(_CLIENT_TIMEOUT)
                line = _read_line(connection, _MAX_REQUEST)
                if not line:
                    return  # e.g. another process checking whether the socket is in use
                try:
                    request = json.loads(line)
                    if not isinstance(request, dict):
                        raise ValueError("Request must be a JSON object.")
                    reply = {"ok": True, **self._handler(request, _peer_uid(connection))}
                except Exception as e:
                    reply = {"ok": False, "error": str(e) or type(e).__name__}
                connection.sendall(json.dumps(reply).encode() + b"\n")
            except OSError as e:
                log.debug("Control socket client went away: %s", e)


def request(path: str, command: str, timeout: float = 1.0, **options: Any) -> dict[str, Any]:
    """Sends a command to the process behind a control socket and returns its reply.

    Raises:
        OSError: If there is no such socket, nobody listens, or access is denied. TimeoutError if there is no answer.
        ValueError: If the reply is invalid.
    """
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        sock.connect(path)
        sock.sendall(json.dumps({"command": command, **options}).encode() + b"\n")
        reply = json.loads(_read_line(sock, _MAX_REPLY))
    if not isinstance(reply, dict):
        raise ValueError("Reply must be a JSON object.")
    return reply


def server_pid(path: str) -> int:
    """Process ID of the server behind a control socket. The kernel answers this, so also if the server hangs.

    Raises:
        OSError: If there is no such socket, nobody listens, or access is denied, and on systems other than Linux.
    """
    if not hasattr(socket, "SO_PEERCRED"):
        raise OSError("only possible on Linux")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(1.0)
        sock.connect(path)
        return _peer(sock)[0]


def stacks_file_for(path: str) -> str:
    """Where the process behind a control socket writes its stacks on SIGUSR1."""
    return os.path.splitext(path)[0] + STACKS_SUFFIX


def _read_line(sock: socket.socket, max_length: int) -> bytes:
    data = b""
    while not data.endswith(b"\n"):
        chunk = sock.recv(65536)
        if not chunk:
            break
        data += chunk
        if len(data) > max_length:
            raise OSError("Message too long.")
    return data


def _remove_stale(path: str) -> None:
    """Removes a socket that an earlier process left behind.

    Raises:
        OSError: If a process still listens on it, or if it is not a socket.
    """
    try:
        if not stat.S_ISSOCK(os.stat(path).st_mode):
            raise FileExistsError(f"{path} exists and is not a socket.")
    except FileNotFoundError:
        return
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(1.0)
        try:
            sock.connect(path)
        except ConnectionRefusedError:
            os.remove(path)
            return
    raise FileExistsError(f"Another process listens on {path}.")


def _peer_uid(connection: socket.socket) -> int | None:
    """User ID of the process at the other end, None where the system doesn't tell (only Linux does it this way)."""
    if not hasattr(socket, "SO_PEERCRED"):
        return None
    return _peer(connection)[1]


def _peer(connection: socket.socket) -> tuple[int, int]:
    """Process and user ID of the process at the other end."""
    credentials = connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    pid, uid, _ = struct.unpack("3i", credentials)
    return pid, uid


__all__ = ["SOCKET_SUFFIX", "ControlServer", "request", "server_pid", "stacks_file_for"]
