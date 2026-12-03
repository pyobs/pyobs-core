"""Looking into a running pyobs process: temporary log levels, and where its threads and tasks are.

Used by the control socket, see specs/plans/2026-12-03-module-control-socket.md. Everything here works from another
thread, also while the event loop is blocked.
"""

from __future__ import annotations

import asyncio
import contextvars
import faulthandler
import logging
import signal
import sys
import threading
from types import FrameType
from typing import Any

log = logging.getLogger(__name__)

LOG_LEVELS = ("critical", "error", "warning", "info", "debug")


class TemporaryLogLevels:
    """Changes levels of loggers and sets them back after a while."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # logger name -> level before the first change, and the timer that sets it back
        self._changed: dict[str, tuple[int, threading.Timer]] = {}

    def set(self, level: str, logger: str = "", minutes: float = 30.0) -> None:
        """Changes the level of a logger. Changing it again replaces the earlier change.

        Args:
            level: One of LOG_LEVELS.
            logger: Name of the logger, e.g. "pyobs_qhyccd". Empty for the root logger, i.e. all that have no own level.
            minutes: When to set it back.

        Raises:
            ValueError: If the level or logger is unknown or the time is not positive.
        """
        if level not in LOG_LEVELS:
            raise ValueError(f"Unknown log level {level!r}, must be one of: {', '.join(LOG_LEVELS)}.")
        # getLogger() would create it, so a typo would go unnoticed
        if logger and logger not in logging.root.manager.loggerDict:
            raise ValueError(f"Unknown logger {logger!r}.")
        if not 0 < minutes * 60 < threading.TIMEOUT_MAX:
            raise ValueError("The number of minutes must be positive.")

        with self._lock:
            target = logging.getLogger(logger)
            original = target.level
            if logger in self._changed:
                original, timer = self._changed[logger]
                timer.cancel()
            # the context has the module name for the log
            context = contextvars.copy_context()
            timer = threading.Timer(minutes * 60, context.run, args=(self._reset, logger))
            timer.daemon = True
            self._changed[logger] = (original, timer)
            target.setLevel(level.upper())
            timer.start()

    def _reset(self, logger: str) -> None:
        with self._lock:
            # a timer that fired while set() replaced it must not undo the new change
            if logger not in self._changed or self._changed[logger][1] is not threading.current_thread():
                return
            original, _ = self._changed.pop(logger)
            logging.getLogger(logger).setLevel(original)
        log.info("Log level of %s is back to normal.", logger or "all loggers")


def stacks(loop: asyncio.AbstractEventLoop) -> dict[str, Any]:
    """Where every thread and every task of the loop is, outermost call first.

    Only files, lines and functions, no values of variables, since those can contain passwords."""
    names = {t.ident: t.name for t in threading.enumerate()}
    threads = []
    for ident, frame in sys._current_frames().items():
        if ident == threading.get_ident():
            continue
        calls: list[str] = []
        current: FrameType | None = frame
        while current is not None:
            calls.append(_call(current, current.f_lineno))
            current = current.f_back
        threads.append({"name": names.get(ident, str(ident)), "stack": calls[::-1]})

    tasks = [{"name": t.get_name(), "stack": _awaited(t.get_coro())} for t in asyncio.all_tasks(loop)]
    threads.sort(key=lambda t: t["name"] != "MainThread")
    return {"threads": threads, "tasks": sorted(tasks, key=lambda t: str(t["name"]))}


def _awaited(coroutine: Any) -> list[str]:
    """The chain of coroutines that a task waits in. Task.get_stack() only has the first one. For a running task, the
    rest is in the stack of its thread."""
    calls = []
    while coroutine is not None:
        # native coroutines, and generators (types.coroutine)
        frame = getattr(coroutine, "cr_frame", None) or getattr(coroutine, "gi_frame", None)
        if frame is None:
            break
        calls.append(_call(frame, frame.f_lineno))
        coroutine = getattr(coroutine, "cr_await", None) or getattr(coroutine, "gi_yieldfrom", None)
    return calls


def _call(frame: FrameType, line: int | None) -> str:
    return f"{frame.f_code.co_filename}:{line} {frame.f_code.co_qualname}"


def dump_stacks_on_signal(path: str) -> None:
    """Makes SIGUSR1 append the stacks of all threads to a file.

    This also works if a C library never gives Python a chance to run, which stops everything else in here. It can't
    show tasks, though."""
    # stays open, the signal handler can't open it
    file = open(path, "w")  # noqa: SIM115
    faulthandler.register(signal.SIGUSR1, file=file, all_threads=True)
    # let the system call that the signal interrupts go on (not possible for sleeps), so that looking at a module that
    # hangs in a driver doesn't make the driver fail
    signal.siginterrupt(signal.SIGUSR1, False)


def catches_signal(pid: int, sig: int) -> bool:
    """Whether a process has a handler for a signal. Without one, SIGUSR1 would end it. Only known on Linux."""
    try:
        with open(f"/proc/{pid}/status") as f:
            mask = next(line for line in f if line.startswith("SigCgt:")).split()[1]
    except (OSError, StopIteration):
        return False
    return bool(int(mask, 16) >> (sig - 1) & 1)


__all__ = [
    "LOG_LEVELS",
    "TemporaryLogLevels",
    "stacks",
    "dump_stacks_on_signal",
    "catches_signal",
]
