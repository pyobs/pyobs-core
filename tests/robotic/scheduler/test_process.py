"""run_in_process: everything here really starts a process, functions have to be at the top level to be found there."""

from __future__ import annotations

import asyncio
import logging
import multiprocessing as mp
import os
import threading
import time
import warnings
from typing import Any

import erfa
import pytest
from astropy.utils import iers

from pyobs.robotic.scheduler._process import run_in_process


def _count(emit: Any, n: int) -> None:
    for i in range(n):
        emit(i)


async def _count_async(emit: Any, n: int) -> None:
    _count(emit, n)


def _emit_and_block(emit: Any) -> None:
    emit(os.getpid())
    time.sleep(600)


def _block(emit: Any) -> None:
    time.sleep(600)


def _busy(emit: Any, seconds: float) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        pass


def _exit(emit: Any) -> None:
    os._exit(3)


def _fail(emit: Any) -> None:
    raise ValueError("boom")


def _log(emit: Any) -> None:
    logging.getLogger("pyobs.test").warning("Hello %s", "world")
    logging.getLogger("pyobs.test").debug("too much")
    try:
        raise ValueError("boom")
    except ValueError:
        logging.getLogger("pyobs.test").exception("Failed.")
    warnings.warn("careful", UserWarning, stacklevel=1)


def _report_astropy(emit: Any) -> None:
    emit((iers.conf.auto_download, len(iers.earth_orientation_table.get()), len(erfa.leap_seconds.get())))


def _is_running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.mark.asyncio
@pytest.mark.parametrize("func", [_count, _count_async])
async def test_yields_items_in_order(func: Any) -> None:
    assert [i async for i in run_in_process(func, 3, abort=asyncio.Event())] == [0, 1, 2]


@pytest.mark.asyncio
async def test_item_arrives_while_running_and_abort_kills_process() -> None:
    abort = asyncio.Event()
    pids = []
    async for pid in run_in_process(_emit_and_block, abort=abort):
        pids.append(pid)
        assert _is_running(pid)
        abort.set()

    assert len(pids) == 1
    assert not _is_running(pids[0])


@pytest.mark.asyncio
async def test_closing_kills_process() -> None:
    process = run_in_process(_emit_and_block, abort=asyncio.Event())
    pid = await anext(process)
    await process.aclose()
    assert not _is_running(pid)


@pytest.mark.asyncio
async def test_cancelling_kills_process() -> None:
    pids = []

    async def consume() -> None:
        async for pid in run_in_process(_emit_and_block, abort=asyncio.Event()):
            pids.append(pid)

    task = asyncio.create_task(consume())
    while not pids:
        await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not _is_running(pids[0])


@pytest.mark.asyncio
async def test_cancelling_during_start_leaves_no_process() -> None:
    before = set(mp.active_children())
    task = asyncio.create_task(anext(run_in_process(_emit_and_block, abort=asyncio.Event())))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert set(mp.active_children()) <= before


@pytest.mark.asyncio
@pytest.mark.parametrize("delay", [0.0, 0.01, 0.05, 0.2, 1.5])
async def test_cancelling_twice_leaves_no_process(delay: float) -> None:
    before = set(mp.active_children())
    task = asyncio.create_task(anext(run_in_process(_block, abort=asyncio.Event())))
    await asyncio.sleep(delay)
    task.cancel()
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    # starting and cleaning up continue in a thread, and a process is only listed after it has started
    async with asyncio.timeout(20):
        while any(t.name.startswith("pyobs-scheduler-process") for t in threading.enumerate()):
            await asyncio.sleep(0.05)
    assert set(mp.active_children()) <= before


@pytest.mark.asyncio
async def test_error_is_raised() -> None:
    with pytest.raises(RuntimeError, match="boom"):
        [i async for i in run_in_process(_fail, abort=asyncio.Event())]


@pytest.mark.asyncio
async def test_exit_without_result_is_raised() -> None:
    with pytest.raises(RuntimeError, match="code 3 without sending a result"):
        [i async for i in run_in_process(_exit, abort=asyncio.Event())]


@pytest.mark.asyncio
async def test_log_messages_arrive(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO):
        [i async for i in run_in_process(_log, abort=asyncio.Event())]

    messages = {(r.name, r.levelname): r.getMessage() for r in caplog.records}
    assert messages["pyobs.test", "WARNING"] == "Hello world"
    assert messages["pyobs.test", "ERROR"].startswith("Failed.\nTraceback")
    assert "ValueError: boom" in messages["pyobs.test", "ERROR"]
    assert "careful" in messages["py.warnings", "WARNING"]
    assert ("pyobs.test", "DEBUG") not in messages


@pytest.mark.asyncio
async def test_uses_tables_of_this_process_and_never_downloads() -> None:
    with iers.earth_orientation_table.set(iers.IERS_B.open()):
        expected = (False, len(iers.IERS_B.open()), len(erfa.leap_seconds.get()))
        assert [i async for i in run_in_process(_report_astropy, abort=asyncio.Event())] == [expected]


@pytest.mark.asyncio
async def test_does_not_block_event_loop() -> None:
    lags = []

    async def watch() -> None:
        while True:
            last = time.monotonic()
            await asyncio.sleep(0.05)
            lags.append(time.monotonic() - last - 0.05)

    watcher = asyncio.create_task(watch())
    [i async for i in run_in_process(_busy, 1.0, abort=asyncio.Event())]
    watcher.cancel()
    assert max(lags) < 0.5
