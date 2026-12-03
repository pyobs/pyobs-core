"""Lets a module ask whoever stops it for more time to shut down.

A module with a long shutdown (e.g. a cooled camera warming up in ``close()``) calls
:func:`extend_stop_timeout`. Depending on how the module was started, that

- sends ``EXTEND_TIMEOUT_USEC`` to systemd, if ``$NOTIFY_SOCKET`` is set (see ``sd_notify(3)``; systemd
  only honors it for ``Type=notify`` services), and/or
- writes the deadline (wall-clock epoch seconds) into a stop file next to the PID file, if the module was
  started with ``--pid-file`` (pyobsd's and web-admin's PID-file mode). They read it with
  :func:`read_stop_deadline` and only send SIGKILL after that deadline.

Without either, it only moves the module's own deadline (see :func:`start_watchdog`).

On the first signal, the application also starts a watchdog thread (:func:`start_watchdog`). It ends the
process with ``os._exit(1)`` if the shutdown runs past the deadline, so a module whose shutdown hangs does not
stay "stopping" forever when nobody is waiting to send SIGKILL (``pyobsd stop --no-wait``, Ctrl+C on
``pyobsd stop``).

A restart (:func:`mark_restarting`) is a shutdown that ends with the same command in the same process
(:func:`restart_process`). Nobody stops the module then, so neither systemd nor the stop file hear about it.
"""

from __future__ import annotations

import contextvars
import json
import logging
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from typing import Any

log = logging.getLogger(__name__)

STOP_FILE_SUFFIX = ".stopping"

# under systemd, the deadline goes into the unit's status text as "stopping, deadline <epoch seconds>"
STATUS_PREFIX = "STATUS=stopping, deadline "

# seconds the watchdog waits past the deadline before ending the process, so that pyobsd's SIGKILL (at the
# deadline) usually comes first, and the module only ends itself when nobody else does
WATCHDOG_GRACE_SECONDS = 5.0

_stop_file: str | None = None

# the module's own deadline (epoch seconds), as last set by mark_stopping()/extend_stop_timeout()
_deadline: float | None = None
_watchdog: threading.Thread | None = None

# during a restart, what the modules want to tell the new process (JSON), otherwise None
_restart_state: str | None = None
RESTART_STATE_ENV = "PYOBS_RESTART_STATE"
KNOWN_OPTIONS_ENV = "PYOBS_KNOWN_OPTIONS"
_restart_warmup = False

# a camera was closed without a warm-up for the restart, so a stop has to wait for the new process, see mark_stopping()
_closed_cold = False
_stop_after_restart = False

# "pyobsd stop" sends SIGTERM and the stop command, which are handled in two threads
_lock = threading.RLock()

# how much time a stop gets until the new process has opened the cold camera and knows how long its warm-up takes
COLD_STOP_SECONDS = 120.0

# where the process was started, so that relative paths on its command line still work after a restart
_start_directory: str | None = None


def stop_file_for(pid_file: str) -> str:
    """Path of the stop file belonging to a PID file."""
    return pid_file + STOP_FILE_SUFFIX


def set_stop_file(path: str | None) -> None:
    """Sets the stop file that :func:`extend_stop_timeout` writes to. Called by the application."""
    global _stop_file
    _stop_file = path


def mark_stopping() -> None:
    """Marks the module as shutting down, without asking for more time. Called by the application on SIGTERM.

    In PID-file mode, the stop file is what makes pyobsd and web-admin show the module as "stopping". The deadline
    written is "now" (or a later one that is already there), which extends nothing, since they always wait at least
    their own stop timeout. Under systemd, sends ``STOPPING=1``. Never raises.

    Turns a restart that is still shutting down into a stop. If a camera was already closed cold, the new process does
    that, once it has opened the camera again."""
    global _deadline, _restart_state, _stop_after_restart
    with _lock:
        restarting = is_restarting()
        if _closed_cold:
            _stop_after_restart = True
        else:
            _restart_state = None
        now = time.time()
        _deadline = max(now + COLD_STOP_SECONDS if _stop_after_restart else now, _deadline or 0.0)
        notify("STOPPING=1")
        if restarting and _deadline > now:
            # nobody was told about this during the restart
            _announce_deadline(_deadline, _deadline - now)
        elif _stop_file is not None:
            _write_deadline(_stop_file, max(now, read_stop_deadline(_stop_file) or 0.0))


def mark_restarting(state: dict[str, Any], warmup: bool = False) -> None:
    """Marks the module as shutting down for a restart. Called by the application.

    systemd must not get ``STOPPING=1``: it would kill the new process after ``TimeoutStopSec``.

    Args:
        state: What the new process gets from :func:`take_restart_state`.
        warmup: Whether cameras have to warm up, see :func:`close_cold`.
    """
    global _deadline, _restart_state, _restart_warmup
    _restart_state = json.dumps(state)
    _restart_warmup = warmup
    _deadline = time.time()


def is_restarting() -> bool:
    """Whether the process starts again after its shutdown."""
    return _restart_state is not None


def close_cold() -> bool:
    """Whether a cooled camera that is about to close can skip its warm-up, since the module starts again right away.
    Only to be called if it then does so."""
    global _closed_cold
    with _lock:
        if not is_restarting() or _restart_warmup:
            return False
        _closed_cold = True
        return True


def is_restarted() -> bool:
    """Whether this process is the result of a restart. Only until :func:`take_restart_state` was called."""
    return RESTART_STATE_ENV in os.environ


def take_restart_state() -> tuple[dict[str, Any], bool]:
    """What the modules had to say before the restart, and whether a camera is still cold from then. Removes it from the
    environment."""
    value = json.loads(os.environ.pop(RESTART_STATE_ENV, "{}"))
    return value.get("state", {}), value.get("cold", False)


def remember_start_directory() -> None:
    """Remembers the working directory for a restart. Called before the process becomes a daemon."""
    global _start_directory
    try:
        _start_directory = os.getcwd()
    except OSError:
        pass  # deleted


def check_restart(known_options: list[str], timeout: float = 60.0) -> None:
    """Runs the same command with ``--check`` in another process. This one still has the old packages loaded after an
    update, so it can't tell whether the new program would start. Blocks for some seconds.

    Args:
        known_options: Options of the config this process was started with, see :func:`pyobs.application.check_config`.
        timeout: How long the check may take.

    Raises:
        ValueError: If the new program would not start.
    """
    command = [*_restart_command(), "--check"]
    try:
        result = subprocess.run(
            command,
            cwd=_start_directory,
            env={**os.environ, KNOWN_OPTIONS_ENV: json.dumps(known_options)},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ValueError(f"Not restarting, the check failed: {e}") from e
    if result.returncode != 0:
        # the last line of a traceback has the error
        lines = result.stderr.strip().splitlines() or [f"exit code {result.returncode}"]
        raise ValueError(f"Not restarting: {lines[-1]}")


def _restart_command() -> list[str]:
    return [sys.executable, *sys.orig_argv[1:]]


def restart_process() -> None:
    """Replaces the running program with the same command, in the same process. Only returns if that fails."""
    assert _restart_state is not None
    try:
        os.environ[RESTART_STATE_ENV] = json.dumps({"state": json.loads(_restart_state), "cold": _closed_cold})
        if _start_directory is not None:
            os.chdir(_start_directory)
        # files opened by C libraries would stay open, e.g. the USB device of a camera. And in a daemon, stdin, stdout
        # and stderr would be closed
        for fd in map(int, os.listdir("/dev/fd")):
            try:
                os.set_inheritable(fd, fd <= 2)
            except OSError:
                pass  # the one of listdir() itself
        _flush_logs()
        # a SIGTERM from now on waits until the new program can handle it, see allow_stop()
        signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTERM})
        if _stop_after_restart:
            signal.pthread_kill(threading.get_ident(), signal.SIGTERM)
        os.execv(sys.executable, _restart_command())
    except OSError as e:
        log.error("Could not restart: %s", e)


def allow_stop() -> None:
    """Lets a SIGTERM through that came during the restart. Called by the application once it can handle it."""
    signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGTERM})


def extend_stop_timeout(seconds: float) -> None:
    """Asks for up to ``seconds`` more time to shut down, counted from now. Never raises."""
    global _deadline
    with _lock:
        _deadline = time.time() + seconds
        if not is_restarting() or _stop_after_restart:
            _announce_deadline(_deadline, seconds)


def _announce_deadline(deadline: float, seconds: float) -> None:
    # systemd doesn't show the extended deadline, so put it into the status text for "pyobsd status"
    notify(f"EXTEND_TIMEOUT_USEC={int(seconds * 1_000_000)}\n{STATUS_PREFIX}{deadline:.3f}")
    if _stop_file is not None:
        _write_deadline(_stop_file, deadline)


def clear_stop_file() -> None:
    """Removes the stop file, if any, and forgets the deadline. Called by the application at the end of its
    shutdown."""
    global _deadline
    _deadline = None
    if _stop_file is None:
        return
    try:
        os.remove(_stop_file)
    except FileNotFoundError:
        pass
    except OSError as e:
        log.warning("Could not remove stop file %s: %s", _stop_file, e)


def read_stop_deadline(path: str) -> float | None:
    """Reads the deadline (epoch seconds) from a stop file, or None if there is no valid one."""
    try:
        with open(path) as f:
            return float(f.read().strip())
    except (OSError, ValueError):
        return None


def parse_status_deadline(status_text: str) -> float | None:
    """Reads the deadline (epoch seconds) from a unit's status text (``StatusText``), as sent by
    :func:`extend_stop_timeout`, or None."""
    prefix = STATUS_PREFIX.removeprefix("STATUS=")
    if not status_text.startswith(prefix):
        return None
    try:
        return float(status_text[len(prefix) :])
    except ValueError:
        return None


def current_deadline() -> float | None:
    """The module's own deadline (epoch seconds), as last set by :func:`mark_stopping` or
    :func:`extend_stop_timeout`, or None."""
    return _deadline


def start_watchdog(stop_timeout: float, grace: float = WATCHDOG_GRACE_SECONDS, interval: float = 1.0) -> None:
    """Starts a daemon thread that ends the process if its shutdown takes too long. Called by the application
    on the first signal; calling it again does nothing.

    "Too long" is the same as for pyobsd: ``stop_timeout`` after now, or later if the module asked for more
    time via :func:`extend_stop_timeout`, plus ``grace``. The thread checks the deadline every ``interval``
    seconds, so later extensions apply. Being a daemon thread, it also covers a hang after ``run()`` returned,
    e.g. while the interpreter waits for a blocked executor thread."""
    global _watchdog
    if _watchdog is not None:
        return
    default_deadline = time.time() + stop_timeout
    # threads start with an empty context, so pass ours on: it has the module name for the log
    _watchdog = threading.Thread(
        target=contextvars.copy_context().run,
        args=(_watch, default_deadline, grace, interval),
        name="pyobs-shutdown-watchdog",
        daemon=True,
    )
    _watchdog.start()


def _watch(default_deadline: float, grace: float, interval: float) -> None:
    last: float | None = None
    while True:
        # keep the last deadline seen, clear_stop_file() resets it at the very end of the shutdown
        last = _deadline if _deadline is not None else last
        deadline = max(default_deadline, last or 0.0) + grace
        now = time.time()
        if now >= deadline:
            break
        time.sleep(min(interval, deadline - now))

    if is_restarting():
        log.error("Shutdown did not finish in time, restarting now.")
        restart_process()
    log.error("Shutdown did not finish in time, exiting now.")
    clear_stop_file()
    _flush_logs()
    os._exit(1)


def _flush_logs() -> None:
    for handler in logging.getLogger().handlers:
        try:
            handler.flush()
        except Exception:
            pass


def notify(message: str) -> bool:
    """Sends one message to systemd's notification socket, without libsystemd.

    Returns:
        True if it was sent, False if ``$NOTIFY_SOCKET`` is not set or sending failed.
    """
    address = os.environ.get("NOTIFY_SOCKET")
    if not address:
        return False
    if address[0] == "@":
        # abstract namespace
        address = "\0" + address[1:]
    elif address[0] != "/":
        log.warning("Unsupported NOTIFY_SOCKET %r, not notifying systemd.", address)
        return False
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM | socket.SOCK_CLOEXEC) as sock:
            sock.connect(address)
            sock.sendall(message.encode())
        return True
    except OSError as e:
        log.warning("Could not notify systemd (%s): %s", message, e)
        return False


def _write_deadline(path: str, deadline: float) -> None:
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with open(tmp, "w") as f:
            f.write(f"{deadline:.3f}\n")
        os.replace(tmp, path)
    except OSError as e:
        log.warning("Could not write stop file %s: %s", path, e)


__all__ = [
    "STOP_FILE_SUFFIX",
    "stop_file_for",
    "set_stop_file",
    "mark_stopping",
    "mark_restarting",
    "is_restarting",
    "close_cold",
    "allow_stop",
    "is_restarted",
    "take_restart_state",
    "remember_start_directory",
    "check_restart",
    "restart_process",
    "extend_stop_timeout",
    "clear_stop_file",
    "read_stop_deadline",
    "parse_status_deadline",
    "current_deadline",
    "start_watchdog",
    "notify",
]
