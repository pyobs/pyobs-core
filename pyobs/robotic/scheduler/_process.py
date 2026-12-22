"""Runs the calculation of a schedule in its own process, so that it cannot block the event loop.

A thread is not enough: astropy holds the GIL often enough to starve the event loop for more than half a second, see
specs/plans/2026-12-22-scheduler-process.md.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import multiprocessing as mp
import pickle
import signal
import traceback
import warnings
from collections.abc import AsyncGenerator, Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from multiprocessing.connection import Connection
from typing import Any

import erfa
from astropy.utils import iers

# how often to look for new messages from the process, in seconds
_POLL_INTERVAL = 0.1


def _raises_runtime_warnings() -> bool:
    """Whether RuntimeWarnings are errors, as set by pyobs.application."""
    return any(f[0] == "error" and f[2] is RuntimeWarning for f in warnings.filters)


@dataclass
class _Settings:
    """Global state of this process that the new one needs as well, since it starts as a fresh interpreter.

    That includes the IERS and leap second tables: the new process would otherwise load them again for every schedule,
    and even download them if they are outdated. Creating this may load them here, if nothing else did before.
    """

    earth_orientation_table: Any = field(default_factory=lambda: iers.earth_orientation_table.get())
    leap_seconds: Any = field(default_factory=lambda: erfa.leap_seconds.get())
    iers_degraded_accuracy: str = field(default_factory=lambda: iers.conf.iers_degraded_accuracy)
    log_level: int = field(default_factory=lambda: logging.getLogger().getEffectiveLevel())
    raise_runtime_warnings: bool = field(default_factory=_raises_runtime_warnings)

    def apply(self, connection: Connection) -> None:
        iers.conf.auto_download = False
        iers.conf.auto_max_age = None
        iers.conf.iers_degraded_accuracy = self.iers_degraded_accuracy
        iers.earth_orientation_table.set(self.earth_orientation_table)
        erfa.leap_seconds.set(self.leap_seconds)

        logging.basicConfig(handlers=[_ConnectionHandler(connection)], level=self.log_level, force=True)
        logging.captureWarnings(True)
        if self.raise_runtime_warnings:
            warnings.filterwarnings("error", category=RuntimeWarning)


class _ConnectionHandler(logging.Handler):
    """Sends log records to the parent process, which has the real handlers."""

    def __init__(self, connection: Connection):
        logging.Handler.__init__(self)
        self._connection = connection

    def emit(self, record: logging.LogRecord) -> None:
        try:
            # arguments and exceptions may not be picklable, so format them here
            message = record.getMessage()
            if record.exc_info:
                message += "\n" + "".join(traceback.format_exception(*record.exc_info)).rstrip()
            attributes = {**record.__dict__, "msg": message, "args": None, "exc_info": None, "exc_text": None}
            self._connection.send(("log", {k: v for k, v in attributes.items() if k in _RECORD_ATTRIBUTES}))
        except Exception:
            self.handleError(record)


_RECORD_ATTRIBUTES = frozenset(logging.makeLogRecord({}).__dict__)


def _run(connection: Connection, settings: _Settings, call: bytes) -> None:
    """Main function of the process.

    Args:
        connection: Connection to send messages to.
        settings: Settings to apply first.
        call: Pickled function and its arguments, only loaded with the settings in place.
    """

    # Ctrl+C reaches all processes of a terminal, the parent takes care of this one
    signal.signal(signal.SIGINT, signal.SIG_IGN)

    try:
        settings.apply(connection)
        func, args = pickle.loads(call)
        result = func(lambda item: connection.send(("item", item)), *args)
        if inspect.iscoroutine(result):
            asyncio.run(result)
        connection.send(("done", None))
    except BrokenPipeError:
        # nobody is listening anymore
        pass
    except Exception:
        connection.send(("error", traceback.format_exc()))


async def run_in_process(func: Callable[..., Any], *args: Any, abort: asyncio.Event) -> AsyncGenerator[Any, None]:
    """Runs a function in a new process and yields the items it emits, as soon as they arrive.

    The process is killed when `abort` is set, which just ends the iteration, and when the iterator is closed.

    Args:
        func: Function to run, either sync or async. Gets a function `emit(item)` as first argument. Needs to be
            picklable, i.e. defined at the top level of a module, same as the arguments and items.
        args: Further arguments for the function.
        abort: Event that stops the process.

    Raises:
        RuntimeError: If the function raised an exception or if the process died.
    """
    # not fork: it can deadlock with threads, copies the state of random generators and hides pickling problems
    loop = asyncio.get_running_loop()
    settings = await loop.run_in_executor(None, _Settings)
    call = pickle.dumps((func, args))
    context = mp.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(
        target=_run,
        args=(sender, settings, call),
        name="pyobs-scheduler",
        daemon=True,
    )

    def stop() -> None:
        if process.pid is not None:
            process.kill()
            process.join()
        sender.close()
        receiver.close()

    # a single thread, so that stop() always runs after start(), even if we get cancelled in between
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pyobs-scheduler-process")
    try:
        # start() waits until the new process has read its arguments
        await asyncio.shield(loop.run_in_executor(executor, process.start))
        # the end of the pipe is only noticed when nobody else holds it
        sender.close()

        while not abort.is_set():
            if not receiver.poll():
                await asyncio.sleep(_POLL_INTERVAL)
                continue

            try:
                kind, value = receiver.recv()
            except (EOFError, OSError):
                await loop.run_in_executor(executor, process.join)
                raise RuntimeError(
                    f"Scheduler process exited with code {process.exitcode} without sending a result."
                ) from None

            if kind == "item":
                yield value
            elif kind == "log":
                logger = logging.getLogger(value["name"])
                if logger.isEnabledFor(value["levelno"]):
                    logger.handle(logging.makeLogRecord(value))
            elif kind == "error":
                raise RuntimeError(f"Scheduler process failed:\n{value}")
            else:
                return

    finally:
        # runs to its end, even if we get cancelled (again) while waiting for it
        stopping = loop.run_in_executor(executor, stop)
        executor.shutdown(wait=False)
        await asyncio.shield(stopping)


__all__ = ["run_in_process"]
