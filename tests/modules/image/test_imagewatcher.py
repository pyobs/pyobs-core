from __future__ import annotations

import asyncio
import io
import logging
import os
import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest
import yaml
from astropy.io import fits

from pyobs.comm.dummy import DummyComm
from pyobs.events import FileWrittenEvent
from pyobs.modules.image import imagewatcher as imagewatcher_module
from pyobs.modules.image.imagewatcher import ImageWatcher
from pyobs.vfs import VirtualFileSystem


def make_watcher(
    destinations=None,
    pattern="*",
    wait_time=0,
    flatten=True,
    poll=False,
    poll_interval=5,
    error_after=9999,
    backoff_cap=3600,
) -> ImageWatcher:
    return ImageWatcher(
        watchpath="/watch",
        destinations=destinations or ["/dest"],
        pattern=pattern,
        wait_time=wait_time,
        flatten=flatten,
        poll=poll,
        poll_interval=poll_interval,
        error_after=error_after,
        backoff_cap=backoff_cap,
        comm=DummyComm(),
        vfs=MagicMock(spec=VirtualFileSystem),
    )


def make_fits_bytes() -> bytes:
    primary = fits.PrimaryHDU()
    sci = fits.ImageHDU(np.zeros((10, 10)), name="SCI")
    sci.header["FNAME"] = "test.fits"
    hdul = fits.HDUList([primary, sci])
    buf = io.BytesIO()
    hdul.writeto(buf)
    return buf.getvalue()


def make_read_write_ctx(data: bytes) -> tuple[MagicMock, MagicMock]:
    read_ctx = MagicMock()
    read_ctx.__aenter__ = AsyncMock(return_value=MagicMock(read=AsyncMock(return_value=data)))
    read_ctx.__aexit__ = AsyncMock(return_value=False)

    write_ctx = MagicMock()
    write_ctx.__aenter__ = AsyncMock(return_value=MagicMock(write=AsyncMock()))
    write_ctx.__aexit__ = AsyncMock(return_value=False)

    return read_ctx, write_ctx


# ── add_file ──────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_add_file_queues_filename() -> None:
    watcher = make_watcher()
    await watcher.add_file("/watch/test.fits")
    assert not watcher._queue.empty()
    filename, _ = watcher._queue.get_nowait()
    assert filename == "/watch/test.fits"


@pytest.mark.asyncio
async def test_add_file_stores_ready_at_time() -> None:
    watcher = make_watcher(wait_time=5)
    before = time.time()
    await watcher.add_file("/watch/test.fits")
    _, ready_at = watcher._queue.get_nowait()
    assert isinstance(ready_at, float)
    assert ready_at >= before + 5.0


@pytest.mark.asyncio
async def test_add_file_twice_queues_once_and_restarts_timer() -> None:
    watcher = make_watcher(wait_time=5)
    await watcher.add_file("/watch/test.fits")
    first = watcher._pending["/watch/test.fits"]
    await asyncio.sleep(0.01)
    await watcher.add_file("/watch/test.fits")
    assert watcher._queue.qsize() == 1
    assert watcher._pending["/watch/test.fits"] > first


@pytest.mark.asyncio
async def test_worker_waits_for_pushed_back_deadline() -> None:
    watcher = make_watcher(wait_time=0.2)
    watcher._process_file = AsyncMock()  # type: ignore[method-assign]
    await watcher.add_file("/watch/test.fits")
    await asyncio.sleep(0.1)
    await watcher.add_file("/watch/test.fits")  # restarts timer
    task = asyncio.create_task(watcher._worker())
    try:
        await asyncio.sleep(0.15)  # past first deadline, before second
        watcher._process_file.assert_not_called()
        await asyncio.sleep(0.2)
        watcher._process_file.assert_called_once_with("/watch/test.fits")
    finally:
        task.cancel()


@pytest.mark.asyncio
async def test_add_file_after_pickup_queues_again() -> None:
    watcher = make_watcher()
    await watcher.add_file("/watch/test.fits")
    watcher._process_file = AsyncMock()  # type: ignore[method-assign]
    task = asyncio.create_task(watcher._worker())
    try:
        await asyncio.sleep(0.05)
        assert "/watch/test.fits" not in watcher._pending
        await watcher.add_file("/watch/test.fits")
        await asyncio.sleep(0.05)
        assert watcher._process_file.call_count == 2
    finally:
        task.cancel()


@pytest.mark.asyncio
async def test_add_file_respects_pattern() -> None:
    watcher = make_watcher(pattern="*.fits")
    await watcher.add_file("/watch/test.fits")
    assert not watcher._queue.empty()


@pytest.mark.asyncio
async def test_add_file_skips_non_matching_pattern() -> None:
    watcher = make_watcher(pattern="*.fits")
    await watcher.add_file("/watch/test.txt")
    assert watcher._queue.empty()


# ── _worker ───────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_worker_copies_file_to_destination() -> None:
    watcher = make_watcher(destinations=["/dest"], wait_time=0)
    data = b"raw data"
    read_ctx, write_ctx = make_read_write_ctx(data)

    def open_side_effect(filename, mode):
        return read_ctx if mode == "rb" else write_ctx

    watcher._vfs.open_file = MagicMock(side_effect=open_side_effect)
    watcher._vfs.remove = AsyncMock(return_value=True)

    watcher._queue.put_nowait(("/watch/test.fits", 0.0))
    task = asyncio.create_task(watcher._worker())
    await asyncio.sleep(0.1)
    task.cancel()
    try:
        await task
    except (asyncio.CancelledError, Exception):
        pass

    assert watcher.current_file is not None
    assert watcher.current_file.filename == "/watch/test.fits"


@pytest.mark.asyncio
async def test_worker_deletes_file_after_success() -> None:
    watcher = make_watcher(destinations=["/dest"], wait_time=0)
    data = b"raw data"
    read_ctx, write_ctx = make_read_write_ctx(data)

    def open_side_effect(filename, mode):
        return read_ctx if mode == "rb" else write_ctx

    watcher._vfs.open_file = MagicMock(side_effect=open_side_effect)
    watcher._vfs.remove = AsyncMock(return_value=True)

    watcher._queue.put_nowait(("/watch/test.fits", 0.0))
    task = asyncio.create_task(watcher._worker())
    await asyncio.sleep(0.1)
    task.cancel()
    try:
        await task
    except (asyncio.CancelledError, Exception):
        pass

    watcher._vfs.remove.assert_called_once_with("/watch/test.fits")


@pytest.mark.asyncio
async def test_worker_formats_fits_filename() -> None:
    watcher = make_watcher(destinations=["/dest/{FNAME}"], wait_time=0)
    data = make_fits_bytes()
    read_ctx, write_ctx = make_read_write_ctx(data)

    def open_side_effect(filename, mode):
        return read_ctx if mode == "rb" else write_ctx

    watcher._vfs.open_file = MagicMock(side_effect=open_side_effect)
    watcher._vfs.remove = AsyncMock(return_value=True)

    watcher._queue.put_nowait(("/watch/img.fits", 0.0))
    task = asyncio.create_task(watcher._worker())
    await asyncio.sleep(0.1)
    task.cancel()
    try:
        await task
    except (asyncio.CancelledError, Exception):
        pass

    assert watcher.current_file is not None
    assert watcher.current_file.out_filename == "/dest/test.fits"


@pytest.mark.asyncio
async def test_worker_requeues_on_write_failure(caplog) -> None:
    """On write failure the file is re-queued and remove is NOT called."""
    watcher = make_watcher(destinations=["/dest"], wait_time=100)
    data = b"raw data"

    read_ctx = MagicMock()
    read_ctx.__aenter__ = AsyncMock(return_value=MagicMock(read=AsyncMock(return_value=data)))
    read_ctx.__aexit__ = AsyncMock(return_value=False)

    write_ctx = MagicMock()
    write_ctx.__aenter__ = AsyncMock(side_effect=OSError("write failed"))
    write_ctx.__aexit__ = AsyncMock(return_value=False)

    def open_side_effect(filename, mode):
        return read_ctx if mode == "rb" else write_ctx

    watcher._vfs.open_file = MagicMock(side_effect=open_side_effect)
    watcher._vfs.remove = AsyncMock(return_value=True)

    watcher._queue.put_nowait(("/watch/test.fits", 0.0))

    with caplog.at_level(logging.WARNING):
        task = asyncio.create_task(watcher._worker())
        await asyncio.sleep(0.05)
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):
            pass

    watcher._vfs.remove.assert_not_called()
    assert "Retrying" in caplog.text


# ── retry / failure handling ────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_worker_requeues_on_read_failure() -> None:
    """Read failures used to be dropped silently (outer generic except, no re-queue); must now
    be retried like write failures -- this is the bug that started this rework."""
    watcher = make_watcher(destinations=["/dest"], wait_time=100)

    read_ctx = MagicMock()
    read_ctx.__aenter__ = AsyncMock(side_effect=OSError("read failed"))
    read_ctx.__aexit__ = AsyncMock(return_value=False)
    watcher._vfs.open_file = MagicMock(return_value=read_ctx)
    watcher._vfs.remove = AsyncMock(return_value=True)

    watcher._queue.put_nowait(("/watch/test.fits", 0.0))
    task = asyncio.create_task(watcher._worker())
    await asyncio.sleep(0.05)
    task.cancel()
    try:
        await task
    except (asyncio.CancelledError, Exception):
        pass

    watcher._vfs.remove.assert_not_called()
    # the worker's own retry loop has already pulled the re-queued item back out to sleep on it
    # (backoff for attempt 1 is 200s given wait_time=100), so the queue being empty at this point
    # is expected -- assert on the retry bookkeeping instead of raw queue contents.
    assert watcher._retry["/watch/test.fits"].attempts == 1


@pytest.mark.asyncio
async def test_worker_success_clears_retry_state() -> None:
    watcher = make_watcher(destinations=["/dest"], wait_time=0)
    watcher._retry["/watch/test.fits"] = imagewatcher_module._RetryState(attempts=3)

    data = b"raw data"
    read_ctx, write_ctx = make_read_write_ctx(data)

    def open_side_effect(filename, mode):
        return read_ctx if mode == "rb" else write_ctx

    watcher._vfs.open_file = MagicMock(side_effect=open_side_effect)
    watcher._vfs.remove = AsyncMock(return_value=True)

    watcher._queue.put_nowait(("/watch/test.fits", 0.0))
    task = asyncio.create_task(watcher._worker())
    await asyncio.sleep(0.1)
    task.cancel()
    try:
        await task
    except (asyncio.CancelledError, Exception):
        pass

    assert "/watch/test.fits" not in watcher._retry


@pytest.mark.asyncio
async def test_worker_cleanup_extra_failure_not_requeued(caplog) -> None:
    """cleanup_extra runs after the file is already removed from watchpath and copied to every
    destination -- a failure there can't be fixed by re-running the pipeline, so it must be
    logged, not re-queued."""
    watcher = make_watcher(destinations=["/dest"], wait_time=0)
    data = b"raw data"
    read_ctx, write_ctx = make_read_write_ctx(data)

    def open_side_effect(filename, mode):
        return read_ctx if mode == "rb" else write_ctx

    watcher._vfs.open_file = MagicMock(side_effect=open_side_effect)
    watcher._vfs.remove = AsyncMock(return_value=True)
    watcher.cleanup_extra = AsyncMock(side_effect=RuntimeError("cleanup broke"))

    watcher._queue.put_nowait(("/watch/test.fits", 0.0))
    with caplog.at_level(logging.ERROR):
        task = asyncio.create_task(watcher._worker())
        await asyncio.sleep(0.1)
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):
            pass

    watcher._vfs.remove.assert_called_once_with("/watch/test.fits")
    assert watcher._queue.empty()
    assert "cleanup_extra failed" in caplog.text


@pytest.mark.parametrize("exc", [FileNotFoundError("gone"), PermissionError("denied"), IsADirectoryError("dir")])
def test_handle_failure_terminal_exception_not_requeued(exc, caplog) -> None:
    """Terminal exceptions are never re-queued, regardless of which phase raised them -- this
    test exercises _handle_failure directly, independent of read vs. write call site."""
    watcher = make_watcher()
    with caplog.at_level(logging.ERROR):
        watcher._handle_failure("/watch/test.fits", exc)
    assert watcher._queue.empty()
    assert "/watch/test.fits" not in watcher._retry
    assert "Giving up" in caplog.text


def test_handle_failure_backoff_grows_and_caps() -> None:
    watcher = make_watcher(wait_time=10, error_after=9999, backoff_cap=25)
    before = time.time()

    watcher._handle_failure("/watch/test.fits", OSError("boom"))  # attempt 1: 10 * 2**1 = 20
    _, ready_at = watcher._queue.get_nowait()
    assert 19 <= ready_at - before <= 21

    watcher._handle_failure("/watch/test.fits", OSError("boom"))  # attempt 2: min(10 * 2**2, 25) = 25
    _, ready_at = watcher._queue.get_nowait()
    assert 24 <= ready_at - before <= 26


def test_handle_failure_alerts_once_after_error_after(monkeypatch, caplog) -> None:
    watcher = make_watcher(wait_time=10, error_after=30, backoff_cap=3600)
    clock = [1000.0]
    monkeypatch.setattr(imagewatcher_module.time, "time", lambda: clock[0])
    # pre-seed retry state so _handle_failure doesn't build a fresh _RetryState via its dataclass
    # default_factory=time.time, which was bound to the real time.time at class-definition time
    # and wouldn't see this monkeypatch.
    watcher._retry["/watch/test.fits"] = imagewatcher_module._RetryState(first_failed_at=clock[0])

    with caplog.at_level(logging.WARNING):
        watcher._handle_failure("/watch/test.fits", OSError("boom"))  # elapsed=0 < error_after
        assert watcher._retry["/watch/test.fits"].alerted is False

        clock[0] += 40  # now past error_after
        watcher._handle_failure("/watch/test.fits", OSError("boom"))
        assert watcher._retry["/watch/test.fits"].alerted is True

        clock[0] += 10  # already alerted -- must not fire a second ERROR
        watcher._handle_failure("/watch/test.fits", OSError("boom"))
        assert watcher._retry["/watch/test.fits"].attempts == 3

    assert caplog.text.count("Still failing on") == 1


# ── FITS-parse gating by filename suffix ──────────────────────────────────────


@pytest.mark.parametrize("name", ["frame.0", "frame.txt", "frame.bin", "frame"])
@pytest.mark.asyncio
async def test_worker_does_not_parse_non_fits_filenames(monkeypatch, name) -> None:
    """A file whose name doesn't look like FITS is still copied as-is to a non-templated
    destination, but is never handed to astropy -- no parse attempt, so no astropy header
    warnings for e.g. raw camera binaries ("frame.0" here, per a real incident)."""
    watcher = make_watcher(destinations=["/dest"], wait_time=0)
    data = b"\x00\x01\x02 raw binary, definitely not fits"
    read_ctx, write_ctx = make_read_write_ctx(data)

    def open_side_effect(filename, mode):
        return read_ctx if mode == "rb" else write_ctx

    watcher._vfs.open_file = MagicMock(side_effect=open_side_effect)
    watcher._vfs.remove = AsyncMock(return_value=True)

    parse_calls = []

    def unexpected_fromstring(_data: bytes):
        parse_calls.append(_data)
        return None

    monkeypatch.setattr(imagewatcher_module.fits.HDUList, "fromstring", staticmethod(unexpected_fromstring))

    watcher._queue.put_nowait((f"/watch/{name}", 0.0))
    task = asyncio.create_task(watcher._worker())
    await asyncio.sleep(0.1)
    task.cancel()
    try:
        await task
    except (asyncio.CancelledError, Exception):
        pass

    assert parse_calls == []
    assert watcher.current_file is not None
    assert watcher.current_file.hdu_list is None
    watcher._vfs.remove.assert_called_once_with(f"/watch/{name}")


@pytest.mark.parametrize("name", ["frame.fits", "frame.fitz", "frame.fits.gz", "frame.fits.fz", "FRAME.FITS"])
@pytest.mark.asyncio
async def test_worker_parses_fits_filename_suffixes(monkeypatch, name) -> None:
    """Files whose names match the FITS suffixes still get the (best-effort) parse attempt."""
    watcher = make_watcher(destinations=["/dest"], wait_time=0)
    data = b"some data"
    read_ctx, write_ctx = make_read_write_ctx(data)

    def open_side_effect(filename, mode):
        return read_ctx if mode == "rb" else write_ctx

    watcher._vfs.open_file = MagicMock(side_effect=open_side_effect)
    watcher._vfs.remove = AsyncMock(return_value=True)

    parse_calls = []

    def recording_fromstring(parsed: bytes):
        parse_calls.append(parsed)
        return MagicMock()

    monkeypatch.setattr(imagewatcher_module.fits.HDUList, "fromstring", staticmethod(recording_fromstring))

    watcher._queue.put_nowait((f"/watch/{name}", 0.0))
    task = asyncio.create_task(watcher._worker())
    await asyncio.sleep(0.1)
    task.cancel()
    try:
        await task
    except (asyncio.CancelledError, Exception):
        pass

    assert parse_calls == [data]
    assert watcher.current_file is not None
    watcher._vfs.remove.assert_called_once_with(f"/watch/{name}")


@pytest.mark.asyncio
async def test_worker_parse_failure_on_fits_name_still_copies_file() -> None:
    """A .fits-named file whose bytes fail to parse (corrupt/truncated) is still copied as-is
    to a non-templated destination -- the parse is best-effort, not a gate on copying."""
    watcher = make_watcher(destinations=["/dest"], wait_time=0)
    data = b"not really fits but named like it"
    read_ctx, write_ctx = make_read_write_ctx(data)

    def open_side_effect(filename, mode):
        return read_ctx if mode == "rb" else write_ctx

    watcher._vfs.open_file = MagicMock(side_effect=open_side_effect)
    watcher._vfs.remove = AsyncMock(return_value=True)

    watcher._queue.put_nowait(("/watch/corrupt.fits", 0.0))
    task = asyncio.create_task(watcher._worker())
    await asyncio.sleep(0.1)
    task.cancel()
    try:
        await task
    except (asyncio.CancelledError, Exception):
        pass

    assert watcher.current_file is not None
    assert watcher.current_file.hdu_list is None
    watcher._vfs.remove.assert_called_once_with("/watch/corrupt.fits")


# ── event-loop responsiveness during file processing ─────────────────────────


@pytest.mark.asyncio
async def test_worker_fits_parse_does_not_block_event_loop(monkeypatch) -> None:
    """A slow FITS parse must not freeze the loop: offloaded, a heartbeat keeps ticking."""
    watcher = make_watcher(destinations=["/dest"], wait_time=0)
    data = b"raw data"
    read_ctx, write_ctx = make_read_write_ctx(data)

    def open_side_effect(filename, mode):
        return read_ctx if mode == "rb" else write_ctx

    watcher._vfs.open_file = MagicMock(side_effect=open_side_effect)

    # the file is fully processed once remove (the last step) is reached
    removed = asyncio.Event()
    watcher._vfs.remove = AsyncMock(side_effect=lambda path: removed.set())

    # simulate a slow, CPU-heavy FITS parse
    def slow_fromstring(_data: bytes):
        time.sleep(0.2)
        return None

    monkeypatch.setattr(imagewatcher_module.fits.HDUList, "fromstring", staticmethod(slow_fromstring))

    watcher._queue.put_nowait(("/watch/test.fits", 0.0))
    worker = asyncio.create_task(watcher._worker())

    heartbeats = 0

    async def heartbeat() -> None:
        nonlocal heartbeats
        while not removed.is_set():
            await asyncio.sleep(0.01)
            heartbeats += 1

    try:
        await asyncio.wait_for(heartbeat(), timeout=5)
    finally:
        worker.cancel()
        try:
            await worker
        except (asyncio.CancelledError, Exception):
            pass

    # ~0.2s of parse at a 10ms heartbeat cadence: the loop should have kept ticking throughout
    # if (and only if) the parse was actually offloaded onto a worker thread.
    assert heartbeats >= 5


# ── process_extra / cleanup_extra ─────────────────────────────────────────────


@pytest.mark.asyncio
async def test_process_extra_returns_true() -> None:
    watcher = make_watcher()
    assert await watcher.process_extra("/watch/test.fits") is True


@pytest.mark.asyncio
async def test_cleanup_extra_is_noop() -> None:
    watcher = make_watcher()
    await watcher.cleanup_extra("/watch/test.fits")


# ── constructor ───────────────────────────────────────────────────────────────


def test_constructor_raises_without_destinations() -> None:
    with pytest.raises(ValueError, match="No filename patterns"):
        ImageWatcher(watchpath="/watch", destinations=[], error_after=0)


def test_constructor_defaults_error_after() -> None:
    """error_after has a default (30 min), so a config that omits it constructs fine -- it is a
    deployment-tunable alert threshold, not a mandatory setting."""
    watcher = ImageWatcher(watchpath="/watch", destinations=["/dest"], vfs=MagicMock(spec=VirtualFileSystem))
    assert watcher._error_after == 1800


# ── flatten ───────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_worker_flattens_nested_path_by_default() -> None:
    """flatten=True (default): a file found in a subdirectory still lands at the destination
    root, keyed only by its basename -- the pre-existing, non-recursive behavior."""
    watcher = make_watcher(destinations=["/dest"], wait_time=0, flatten=True)
    data = b"raw data"
    read_ctx, write_ctx = make_read_write_ctx(data)

    def open_side_effect(filename, mode):
        return read_ctx if mode == "rb" else write_ctx

    watcher._vfs.open_file = MagicMock(side_effect=open_side_effect)
    watcher._vfs.remove = AsyncMock(return_value=True)

    watcher._queue.put_nowait(("/watch/2026/09/02/test.fits", 0.0))
    task = asyncio.create_task(watcher._worker())
    await asyncio.sleep(0.1)
    task.cancel()
    try:
        await task
    except (asyncio.CancelledError, Exception):
        pass

    assert watcher.current_file is not None
    assert watcher.current_file.out_filename == "/dest/test.fits"


@pytest.mark.asyncio
async def test_worker_preserves_relative_path_when_not_flattened() -> None:
    """flatten=False: a file found in a subdirectory keeps that subdirectory structure under
    the destination."""
    watcher = make_watcher(destinations=["/dest"], wait_time=0, flatten=False)
    data = b"raw data"
    read_ctx, write_ctx = make_read_write_ctx(data)

    def open_side_effect(filename, mode):
        return read_ctx if mode == "rb" else write_ctx

    watcher._vfs.open_file = MagicMock(side_effect=open_side_effect)
    watcher._vfs.remove = AsyncMock(return_value=True)

    watcher._queue.put_nowait(("/watch/2026/09/02/test.fits", 0.0))
    task = asyncio.create_task(watcher._worker())
    await asyncio.sleep(0.1)
    task.cancel()
    try:
        await task
    except (asyncio.CancelledError, Exception):
        pass

    assert watcher.current_file is not None
    assert watcher.current_file.out_filename == "/dest/2026/09/02/test.fits"


@pytest.mark.asyncio
async def test_worker_flatten_false_still_uses_fits_header_template() -> None:
    """flatten only governs the non-templated branch -- a {placeholder} destination pattern
    is unaffected either way."""
    watcher = make_watcher(destinations=["/dest/{FNAME}"], wait_time=0, flatten=False)
    data = make_fits_bytes()
    read_ctx, write_ctx = make_read_write_ctx(data)

    def open_side_effect(filename, mode):
        return read_ctx if mode == "rb" else write_ctx

    watcher._vfs.open_file = MagicMock(side_effect=open_side_effect)
    watcher._vfs.remove = AsyncMock(return_value=True)

    watcher._queue.put_nowait(("/watch/2026/09/02/img.fits", 0.0))
    task = asyncio.create_task(watcher._worker())
    await asyncio.sleep(0.1)
    task.cancel()
    try:
        await task
    except (asyncio.CancelledError, Exception):
        pass

    assert watcher.current_file is not None
    assert watcher.current_file.out_filename == "/dest/test.fits"


# ── recursive polling / initial scan ────────────────────────────────────────────


@pytest.mark.asyncio
async def test_watch_poll_picks_up_nested_files() -> None:
    watcher = make_watcher(poll=True, poll_interval=0)
    # side_effect list: first call is the initial scan (empty), every call after returns the
    # nested file -- avoids relying on list exhaustion to end the test (that would raise
    # StopAsyncIteration inside the task instead of the explicit cancel below doing it).
    watcher._vfs.find = AsyncMock(
        side_effect=lambda *a, **kw: [] if watcher._vfs.find.call_count == 1 else ["2026/09/02/test.fits"]
    )

    added: list[str] = []

    async def fake_add_file(filename: str) -> None:
        added.append(filename)

    watcher.add_file = fake_add_file

    task = asyncio.create_task(watcher._watch_poll())
    await asyncio.sleep(0.05)
    task.cancel()
    try:
        await task
    except (asyncio.CancelledError, Exception):
        pass

    assert added == ["/watch/2026/09/02/test.fits"]
    # pattern filtering happens in add_file, not here: find() is always called unfiltered
    watcher._vfs.find.assert_called_with("/watch", "*")


@pytest.mark.asyncio
async def test_watch_poll_and_inotify_apply_pattern_consistently() -> None:
    """Regression for a review finding: poll mode used to pre-filter find() by pattern (matched
    per-directory against each entry's basename), while inotify mode only ever filtered in
    add_file (matched against the full path) -- a real behavioral divergence for a pattern like
    "*2026*" against a file under a "2026/" subdirectory. Both now defer entirely to add_file, so
    this exercises the real (unmocked) add_file to prove the filtering actually happens there."""
    watcher = make_watcher(poll=True, poll_interval=0, pattern="*.fits")
    found = ["2026/keep.fits", "2026/skip.txt"]
    # first call (the initial baseline scan) sees nothing yet, so the files "found" afterward
    # register as new and get queued
    watcher._vfs.find = AsyncMock(side_effect=lambda *a, **kw: [] if watcher._vfs.find.call_count == 1 else found)

    task = asyncio.create_task(watcher._watch_poll())
    await asyncio.sleep(0.05)
    task.cancel()
    try:
        await task
    except (asyncio.CancelledError, Exception):
        pass

    # find() itself is unfiltered ("*"); only the .fits file survives add_file's own check
    watcher._vfs.find.assert_called_with("/watch", "*")
    queued = []
    while not watcher._queue.empty():
        filename, _ = watcher._queue.get_nowait()
        queued.append(filename)
    assert queued == ["/watch/2026/keep.fits"]


@pytest.mark.asyncio
async def test_watch_poll_respects_poll_interval() -> None:
    """Regression: the pre-existing implementation never awaited poll_interval at all, so it
    busy-looped. Confirm the sleep is actually observed between iterations."""
    watcher = make_watcher(poll=True, poll_interval=123)
    watcher._vfs.find = AsyncMock(return_value=[])

    sleep_calls: list[float] = []
    real_sleep = asyncio.sleep

    async def fake_sleep(seconds: float) -> None:
        sleep_calls.append(seconds)
        if len(sleep_calls) >= 2:
            raise asyncio.CancelledError
        await real_sleep(0)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(imagewatcher_module.asyncio, "sleep", fake_sleep)
        task = asyncio.create_task(watcher._watch_poll())
        try:
            await task
        except (asyncio.CancelledError, Exception):
            pass

    assert sleep_calls[:2] == [123, 123]


@pytest.mark.asyncio
async def test_open_scans_nested_files() -> None:
    watcher = make_watcher()
    watcher._vfs.find = AsyncMock(return_value=["2026/09/02/test.fits"])

    added: list[str] = []

    async def fake_add_file(filename: str) -> None:
        added.append(filename)

    watcher.add_file = fake_add_file

    await watcher.open()

    assert added == ["/watch/2026/09/02/test.fits"]
    watcher._vfs.find.assert_called_once_with("/watch", "*")


# ── recursive inotify watching (real filesystem) ────────────────────────────────


@pytest.mark.asyncio
async def test_watch_inotify_picks_up_file_in_new_nested_subdirectory(tmp_path: Path) -> None:
    """A directory created after the watcher starts, containing a file, is still picked up --
    covering the CREATE-then-write-into-it pattern (e.g. an observation's per-run directory)."""
    watcher = make_watcher()
    watcher._vfs.local_path = AsyncMock(return_value=str(tmp_path))

    added: list[str] = []

    async def fake_add_file(filename: str) -> None:
        added.append(filename)

    watcher.add_file = fake_add_file

    task = asyncio.create_task(watcher._watch_inotify())
    await asyncio.sleep(0.1)

    sub = tmp_path / "2026" / "09" / "02"
    sub.mkdir(parents=True)
    await asyncio.sleep(0.1)
    (sub / "test.fits").write_bytes(b"data")

    await asyncio.sleep(0.3)
    task.cancel()
    try:
        await task
    except (asyncio.CancelledError, Exception):
        pass

    assert added == ["/watch/2026/09/02/test.fits"]


@pytest.mark.asyncio
async def test_watch_inotify_survives_delete_and_recreate_of_watched_directory(tmp_path: Path) -> None:
    """The watched root's subdirectory being deleted and recreated (e.g. pyftscontrol's
    create_observation_directory, which rmtree()s and re-mkdir()s the same "tmp" scratch dir
    before every run) must not silently stop future files in it from being detected."""
    watcher = make_watcher()
    watcher._vfs.local_path = AsyncMock(return_value=str(tmp_path))

    added: list[str] = []

    async def fake_add_file(filename: str) -> None:
        added.append(filename)

    watcher.add_file = fake_add_file

    task = asyncio.create_task(watcher._watch_inotify())
    await asyncio.sleep(0.1)

    scratch = tmp_path / "tmp"
    scratch.mkdir()
    await asyncio.sleep(0.1)
    (scratch / "first.fits").write_bytes(b"data")
    await asyncio.sleep(0.1)

    # delete and recreate the same directory, as pyftscontrol does before every observation
    (scratch / "first.fits").unlink()
    scratch.rmdir()
    await asyncio.sleep(0.1)
    scratch.mkdir()
    await asyncio.sleep(0.1)
    (scratch / "second.fits").write_bytes(b"data")

    await asyncio.sleep(0.3)
    task.cancel()
    try:
        await task
    except (asyncio.CancelledError, Exception):
        pass

    assert "/watch/tmp/first.fits" in added
    assert "/watch/tmp/second.fits" in added


@pytest.mark.asyncio
async def test_watch_inotify_survives_rename_into_watched_tree(tmp_path: Path) -> None:
    """A directory renamed (moved) into its final location within the watched tree -- as
    pyftscontrol's move_observation_directory does -- must still be watched afterward, including
    files written into it after the rename."""
    # both the scratch dir and the destination's parent tree exist before the watcher starts,
    # so they're covered by the initial recursive watch -- isolates the rename/MOVED_FROM+
    # MOVED_TO handling from the (separately covered) CREATE-triggered sub-watch timing.
    scratch = tmp_path / "tmp"
    scratch.mkdir()
    final_dir = tmp_path / "2026" / "09" / "02"
    final_dir.parent.mkdir(parents=True)

    watcher = make_watcher()
    watcher._vfs.local_path = AsyncMock(return_value=str(tmp_path))

    added: list[str] = []

    async def fake_add_file(filename: str) -> None:
        added.append(filename)

    watcher.add_file = fake_add_file

    task = asyncio.create_task(watcher._watch_inotify())
    await asyncio.sleep(0.1)

    scratch.rename(final_dir)
    await asyncio.sleep(0.1)

    # written after the rename, at the new (final) location
    (final_dir / "result.fits").write_bytes(b"data")

    await asyncio.sleep(0.3)
    task.cancel()
    try:
        await task
    except (asyncio.CancelledError, Exception):
        pass

    assert added == ["/watch/2026/09/02/result.fits"]


@pytest.mark.asyncio
async def test_watch_inotify_picks_up_file_renamed_into_watched_dir(tmp_path: Path) -> None:
    watch = tmp_path / "watch"
    watch.mkdir()
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    watcher = make_watcher()
    watcher._watchpath = "/watch"
    watcher.vfs.local_path = AsyncMock(return_value=str(watch))  # type: ignore[method-assign]
    added: list[str] = []

    async def fake_add(filename: str) -> None:
        added.append(filename)

    watcher.add_file = fake_add  # type: ignore[method-assign]
    task = asyncio.create_task(watcher._watch_inotify())
    try:
        await asyncio.sleep(0.2)
        (incoming / "a.slc").write_bytes(b"x")
        (incoming / "a.slc").rename(watch / "a.slc")
        (incoming / "d").mkdir()
        (incoming / "d").rename(watch / "d")  # directory moves must not be added as files
        await asyncio.sleep(0.3)
    finally:
        task.cancel()
    assert added == ["/watch/a.slc"]


@pytest.mark.asyncio
async def test_watch_inotify_scans_directory_renamed_in_with_files(tmp_path: Path) -> None:
    """Files already inside a directory when it's renamed into the tree never produce an event
    of their own, so the moved-in directory has to be scanned."""
    watch = tmp_path / "watch"
    watch.mkdir()
    scratch = tmp_path / "scratch" / "obs"
    (scratch / "sub").mkdir(parents=True)
    (scratch / "a.slc").write_bytes(b"x")
    (scratch / "sub" / "b.slc").write_bytes(b"x")
    watcher = make_watcher()
    watcher._watchpath = "/watch"
    watcher._vfs.find = AsyncMock(side_effect=lambda path, pattern: ["a.slc", "sub/b.slc"])  # type: ignore[method-assign]
    watcher._vfs.local_path = AsyncMock(return_value=str(watch))  # type: ignore[method-assign]
    added: list[str] = []

    async def fake_add(filename: str) -> None:
        added.append(filename)

    watcher.add_file = fake_add  # type: ignore[method-assign]
    task = asyncio.create_task(watcher._watch_inotify())
    try:
        await asyncio.sleep(0.2)
        scratch.rename(watch / "obs")
        await asyncio.sleep(0.3)
    finally:
        task.cancel()
    watcher._vfs.find.assert_called_with("/watch/obs", "*")
    assert sorted(added) == ["/watch/obs/a.slc", "/watch/obs/sub/b.slc"]


@pytest.mark.asyncio
async def test_scan_directory_skips_files_being_processed() -> None:
    watcher = make_watcher()
    watcher._vfs.find = AsyncMock(return_value=["a.slc", "b.slc"])  # type: ignore[method-assign]
    watcher._active.add("/watch/obs/a.slc")
    await watcher._scan_directory("/watch/obs")
    assert list(watcher._pending) == ["/watch/obs/b.slc"]


@pytest.mark.asyncio
async def test_worker_marks_file_active_while_processing() -> None:
    watcher = make_watcher()
    seen: list[bool] = []

    async def fake_process(filename: str) -> None:
        seen.append(filename in watcher._active)

    watcher._process_file = fake_process  # type: ignore[method-assign]
    await watcher.add_file("/watch/test.fits")
    await run_worker(watcher)
    assert seen == [True]
    assert not watcher._active


@pytest.mark.asyncio
async def test_watch_inotify_restarts_on_oserror(monkeypatch) -> None:
    """Regression for a review finding: asyncinotify's own add_watch/rm_watch (inside
    watch_recursive()) can raise OSError if a directory vanishes between an event being received
    and the library acting on it -- real under directory churn, not hypothetical. Confirm
    _watch_inotify catches it and restarts with a fresh RecursiveWatcher instead of letting the
    whole background task die."""
    from asyncinotify import Mask

    watcher = make_watcher()
    watcher._vfs.local_path = AsyncMock(return_value="/some/local/path")

    added: list[str] = []

    async def fake_add_file(filename: str) -> None:
        added.append(filename)

    watcher.add_file = fake_add_file

    class FakeEvent:
        def __init__(self, path: Path) -> None:
            self.path = path
            self.mask = Mask.CLOSE_WRITE

    attempts = 0

    class FakeRecursiveWatcher:
        def __init__(self, path: Path, mask: object) -> None:
            nonlocal attempts
            attempts += 1
            self._attempt = attempts

        async def watch_recursive(self):
            if self._attempt == 1:
                # simulate a directory vanishing mid-scan, as asyncinotify's own bookkeeping would
                raise OSError("directory vanished mid-scan")
            yield FakeEvent(Path("/some/local/path/test.fits"))
            await asyncio.sleep(3600)  # stay "alive" until the test cancels it

    monkeypatch.setattr("asyncinotify.RecursiveWatcher", FakeRecursiveWatcher)

    task = asyncio.create_task(watcher._watch_inotify())
    await asyncio.sleep(0.1)
    task.cancel()
    try:
        await task
    except (asyncio.CancelledError, Exception):
        pass

    assert attempts == 2, "expected a fresh RecursiveWatcher after the first one's OSError"
    assert added == ["/watch/test.fits"]


@pytest.mark.xfail(strict=True, reason="known asyncinotify/kernel-level race, see docstring")
@pytest.mark.asyncio
async def test_watch_inotify_loses_race_on_rename_into_freshly_created_deep_dir(tmp_path: Path) -> None:
    """Known gap, not a bug we can fix here: when a *destination* directory tree that doesn't
    exist yet is created and something is renamed into it before this process's asyncio loop
    gets scheduled to consume the resulting CREATE event(s) and add a watch, the move is never
    seen -- inotify only reports events for already-watched parents, and nothing later
    re-discovers the miss. Reproduced directly against asyncinotify.RecursiveWatcher outside
    pytest too, so this is a genuine kernel/library-level race, not a mock or test artifact; the
    upstream example script (asyncinotify's examples/recursivewatch.py) documents the same
    caveat ("doing two changes on a directory before the program has a time to handle it").

    Practical exposure for a consumer building on this: only the *first* write into a brand-new
    multi-level destination directory (e.g. a new {year}/{month} not yet on disk) is at risk --
    every subsequent one that day is a no-op mkdir, no CREATE event, no race. Mitigation belongs
    at the consumer/deployment level (e.g. a periodic reconciliation re-scan, the standard fix for
    inotify-based systems), not in ImageWatcher itself.
    """
    watcher = make_watcher()
    watcher._vfs.local_path = AsyncMock(return_value=str(tmp_path))

    added: list[str] = []

    async def fake_add_file(filename: str) -> None:
        added.append(filename)

    watcher.add_file = fake_add_file

    task = asyncio.create_task(watcher._watch_inotify())
    await asyncio.sleep(0.1)

    scratch = tmp_path / "tmp"
    scratch.mkdir()
    await asyncio.sleep(0.1)

    # created and renamed-into with no yield in between: the watcher process has no chance to
    # consume the CREATE event(s) for the new tree before the rename fires.
    final_dir = tmp_path / "2026" / "09" / "02"
    final_dir.parent.mkdir(parents=True)
    scratch.rename(final_dir)
    await asyncio.sleep(0.1)

    (final_dir / "result.fits").write_bytes(b"data")

    await asyncio.sleep(0.3)
    task.cancel()
    try:
        await task
    except (asyncio.CancelledError, Exception):
        pass

    assert added == ["/watch/2026/09/02/result.fits"]


# ── FileWrittenEvent ──────────────────────────────────────────────────────────


async def run_worker(watcher: ImageWatcher, seconds: float = 0.1) -> None:
    task = asyncio.create_task(watcher._worker())
    await asyncio.sleep(seconds)
    task.cancel()
    try:
        await task
    except (asyncio.CancelledError, Exception):
        pass


def sent_filenames(watcher: ImageWatcher) -> list[str]:
    return [c.args[0].filename for c in watcher._comm.send_event.call_args_list]  # type: ignore[union-attr]


@pytest.mark.asyncio
async def test_worker_sends_file_written_event() -> None:
    watcher = make_watcher(destinations=["/dest"])
    read_ctx, write_ctx = make_read_write_ctx(b"raw data")
    watcher._vfs.open_file = MagicMock(side_effect=lambda f, mode: read_ctx if mode == "rb" else write_ctx)
    watcher._vfs.remove = AsyncMock(return_value=True)
    watcher._comm.send_event = AsyncMock()  # type: ignore[union-attr]

    watcher._queue.put_nowait(("/watch/test.fits", 0.0))
    await run_worker(watcher)

    watcher._comm.send_event.assert_called_once()  # type: ignore[union-attr]
    event = watcher._comm.send_event.call_args.args[0]  # type: ignore[union-attr]
    assert isinstance(event, FileWrittenEvent)
    assert event.filename == "/dest/test.fits"


@pytest.mark.asyncio
async def test_worker_sends_one_event_per_destination() -> None:
    watcher = make_watcher(destinations=["/a", "/b"])
    read_ctx, write_ctx = make_read_write_ctx(b"raw data")
    watcher._vfs.open_file = MagicMock(side_effect=lambda f, mode: read_ctx if mode == "rb" else write_ctx)
    watcher._vfs.remove = AsyncMock(return_value=True)
    watcher._comm.send_event = AsyncMock()  # type: ignore[union-attr]

    watcher._queue.put_nowait(("/watch/test.fits", 0.0))
    await run_worker(watcher)

    assert sent_filenames(watcher) == ["/a/test.fits", "/b/test.fits"]


@pytest.mark.asyncio
async def test_worker_event_sent_before_process_extra() -> None:
    watcher = make_watcher(destinations=["/dest"])
    read_ctx, write_ctx = make_read_write_ctx(b"raw data")
    watcher._vfs.open_file = MagicMock(side_effect=lambda f, mode: read_ctx if mode == "rb" else write_ctx)
    watcher._vfs.remove = AsyncMock(return_value=True)

    order: list[str] = []
    watcher._comm.send_event = AsyncMock(side_effect=lambda e: order.append("event"))  # type: ignore[union-attr]

    async def process_extra(filename: str) -> bool:
        order.append("process_extra")
        return True

    watcher.process_extra = process_extra  # type: ignore[method-assign]

    watcher._queue.put_nowait(("/watch/test.fits", 0.0))
    await run_worker(watcher)

    assert order == ["event", "process_extra"]


@pytest.mark.asyncio
async def test_worker_retry_resends_earlier_destination() -> None:
    """Documents the known duplicate: a failing later destination re-queues the file, so the
    earlier destination is written (and announced) again."""
    watcher = make_watcher(destinations=["/a", "/b"], wait_time=0)
    read_ctx, write_ctx = make_read_write_ctx(b"raw data")
    failed = [False]

    def open_side_effect(filename, mode):
        if mode == "rb":
            return read_ctx
        if filename.startswith("/b") and not failed[0]:
            failed[0] = True
            raise OSError("destination down")
        return write_ctx

    watcher._vfs.open_file = MagicMock(side_effect=open_side_effect)
    watcher._vfs.remove = AsyncMock(return_value=True)
    watcher._comm.send_event = AsyncMock()  # type: ignore[union-attr]

    watcher._queue.put_nowait(("/watch/test.fits", 0.0))
    await run_worker(watcher)

    assert sent_filenames(watcher) == ["/a/test.fits", "/a/test.fits", "/b/test.fits"]


@pytest.mark.asyncio
async def test_worker_send_failure_does_not_requeue(caplog) -> None:
    watcher = make_watcher(destinations=["/dest"])
    read_ctx, write_ctx = make_read_write_ctx(b"raw data")
    watcher._vfs.open_file = MagicMock(side_effect=lambda f, mode: read_ctx if mode == "rb" else write_ctx)
    watcher._vfs.remove = AsyncMock(return_value=True)
    watcher._comm.send_event = AsyncMock(side_effect=RuntimeError("pubsub down"))  # type: ignore[union-attr]

    watcher._queue.put_nowait(("/watch/test.fits", 0.0))
    with caplog.at_level(logging.WARNING):
        await run_worker(watcher)

    watcher._comm.send_event.assert_called_once()  # type: ignore[union-attr]
    watcher._vfs.remove.assert_called_once_with("/watch/test.fits")
    assert watcher._retry == {}
    assert watcher._queue.empty()
    assert "Could not send FileWrittenEvent" in caplog.text


@pytest.mark.asyncio
async def test_worker_without_comm_still_copies() -> None:
    watcher = make_watcher(destinations=["/dest"])
    watcher._comm = None
    read_ctx, write_ctx = make_read_write_ctx(b"raw data")
    watcher._vfs.open_file = MagicMock(side_effect=lambda f, mode: read_ctx if mode == "rb" else write_ctx)
    watcher._vfs.remove = AsyncMock(return_value=True)

    watcher._queue.put_nowait(("/watch/test.fits", 0.0))
    await run_worker(watcher)

    watcher._vfs.remove.assert_called_once_with("/watch/test.fits")
    assert watcher._retry == {}


@pytest.mark.asyncio
async def test_open_registers_file_written_event() -> None:
    watcher = make_watcher()
    watcher._vfs.find = AsyncMock(return_value=[])
    watcher._comm.register_event = AsyncMock()  # type: ignore[union-attr]

    await watcher.open()

    watcher._comm.register_event.assert_any_call(FileWrittenEvent)  # type: ignore[union-attr]


# ── remove_empty_dirs ────────────────────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize("remove_empty_dirs", [True, False])
async def test_remove_empty_dirs(remove_empty_dirs) -> None:
    watcher = ImageWatcher(
        watchpath="/watch",
        destinations=["/dest"],
        wait_time=0,
        remove_empty_dirs=remove_empty_dirs,
        comm=DummyComm(),
        vfs=MagicMock(spec=VirtualFileSystem),
    )
    read_ctx, write_ctx = make_read_write_ctx(b"data")
    watcher._vfs.open_file = MagicMock(side_effect=lambda f, mode: read_ctx if mode == "rb" else write_ctx)
    watcher._vfs.remove = AsyncMock(return_value=True)
    watcher._vfs.rmdir = AsyncMock(return_value=True)
    watcher._queue.put_nowait(("/watch/2026/12/01/frame.jpg", 0.0))

    await run_worker(watcher)

    watcher._vfs.remove.assert_called_once_with("/watch/2026/12/01/frame.jpg")
    if remove_empty_dirs:
        assert [c.args[0] for c in watcher._vfs.rmdir.call_args_list] == [
            "/watch/2026/12/01",
            "/watch/2026/12",
            "/watch/2026",
        ]
    else:
        watcher._vfs.rmdir.assert_not_called()


# ── keep ─────────────────────────────────────────────────────────────────────


def make_keep_watcher(tmp_path: Path, **kwargs) -> ImageWatcher:
    """A keep-mode watcher on real local directories: watch/, dest/ and the pyobs root storage/."""
    for d in ("watch", "dest", "storage"):
        (tmp_path / d).mkdir(exist_ok=True)
    return ImageWatcher(
        watchpath="/watch/",
        destinations=["/dest/"],
        wait_time=0,
        poll=True,
        poll_interval=3600,  # only the initial scan and add_file find files
        keep=True,
        comm=DummyComm(),
        vfs={
            "class": "pyobs.vfs.VirtualFileSystem",
            "roots": {
                "watch": {"class": "pyobs.vfs.LocalFile", "root": str(tmp_path / "watch")},
                "dest": {"class": "pyobs.vfs.LocalFile", "root": str(tmp_path / "dest")},
                "pyobs": {"class": "pyobs.vfs.LocalFile", "root": str(tmp_path / "storage")},
            },
        },
        **kwargs,
    )


def write_file(path: Path, mtime: float, data: bytes = b"data") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    os.utime(path, (mtime, mtime))


# DummyComm names the module "module"
STATE = Path("storage") / "modules" / "module" / "imagewatcher.yaml"


def state_of(tmp_path: Path) -> dict:
    return yaml.safe_load((tmp_path / STATE).read_text())


def write_state(tmp_path: Path, content: str) -> None:
    path = tmp_path / STATE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)


async def run_keep(watcher: ImageWatcher, seconds: float = 0.3, during=None) -> None:
    await watcher.open()
    try:
        await asyncio.sleep(seconds)
        if during is not None:
            await during()
            await asyncio.sleep(seconds)
    finally:
        await watcher.close()


@pytest.mark.asyncio
async def test_keep_first_start_skips_existing_files(tmp_path: Path) -> None:
    write_file(tmp_path / "watch" / "old.fits", time.time() - 3600)
    before = time.time()

    await run_keep(make_keep_watcher(tmp_path))

    assert not (tmp_path / "dest" / "old.fits").exists()
    assert (tmp_path / "watch" / "old.fits").exists()
    state = state_of(tmp_path)
    assert state["mtime"] >= before and state["path"] == ""


@pytest.mark.asyncio
async def test_keep_copies_keeps_and_remembers(tmp_path: Path) -> None:
    write_state(tmp_path, "mtime: 1000.0\npath: ''\n")
    write_file(tmp_path / "watch" / "2026" / "a.fits", 2000.0)
    write_file(tmp_path / "watch" / "2026" / "b.fits", 3000.0)

    await run_keep(make_keep_watcher(tmp_path))

    assert (tmp_path / "dest" / "a.fits").read_bytes() == b"data"
    assert (tmp_path / "dest" / "b.fits").read_bytes() == b"data"
    # kept, and so is their directory
    assert (tmp_path / "watch" / "2026" / "a.fits").exists()
    assert (tmp_path / "watch" / "2026" / "b.fits").exists()
    assert state_of(tmp_path) == {"mtime": 3000.0, "path": "2026/b.fits"}


@pytest.mark.asyncio
async def test_keep_restart_only_processes_newer_files(tmp_path: Path) -> None:
    write_state(tmp_path, "mtime: 1000.0\npath: ''\n")
    write_file(tmp_path / "watch" / "a.fits", 2000.0)
    await run_keep(make_keep_watcher(tmp_path))
    (tmp_path / "dest" / "a.fits").unlink()

    # restart with one new file
    write_file(tmp_path / "watch" / "b.fits", 3000.0)
    await run_keep(make_keep_watcher(tmp_path))

    assert not (tmp_path / "dest" / "a.fits").exists()
    assert (tmp_path / "dest" / "b.fits").exists()
    assert state_of(tmp_path) == {"mtime": 3000.0, "path": "b.fits"}


@pytest.mark.asyncio
async def test_keep_same_mtime_ordered_by_path(tmp_path: Path) -> None:
    write_state(tmp_path, "mtime: 2000.0\npath: b.fits\n")
    write_file(tmp_path / "watch" / "a.fits", 2000.0)
    write_file(tmp_path / "watch" / "c.fits", 2000.0)

    await run_keep(make_keep_watcher(tmp_path))

    assert not (tmp_path / "dest" / "a.fits").exists()
    assert (tmp_path / "dest" / "c.fits").exists()


@pytest.mark.asyncio
async def test_keep_file_appearing_while_running_is_processed_despite_old_mtime(tmp_path: Path) -> None:
    write_state(tmp_path, "mtime: 5000.0\npath: ''\n")
    watcher = make_keep_watcher(tmp_path)

    async def copy_with_preserved_mtime() -> None:
        write_file(tmp_path / "watch" / "late.fits", 1000.0)
        await watcher.add_file("/watch/late.fits")

    await run_keep(watcher, during=copy_with_preserved_mtime)

    assert (tmp_path / "dest" / "late.fits").exists()
    # the mark never moves backwards
    assert state_of(tmp_path) == {"mtime": 5000.0, "path": ""}


@pytest.mark.asyncio
@pytest.mark.parametrize("content", ["not: [valid", "mtime: soon\npath: x\n", "- 1\n- 2\n"])
async def test_keep_unusable_state_counts_as_first_start(tmp_path: Path, content: str, caplog) -> None:
    write_state(tmp_path, content)
    write_file(tmp_path / "watch" / "old.fits", time.time() - 3600)

    with caplog.at_level(logging.WARNING):
        await run_keep(make_keep_watcher(tmp_path))

    assert not (tmp_path / "dest" / "old.fits").exists()
    assert "Can't read state file" in caplog.text
    assert state_of(tmp_path)["path"] == ""


@pytest.mark.asyncio
async def test_keep_state_write_failure_does_not_retry_file(tmp_path: Path, caplog) -> None:
    write_state(tmp_path, "mtime: 1000.0\npath: ''\n")
    write_file(tmp_path / "watch" / "a.fits", 2000.0)
    watcher = make_keep_watcher(tmp_path)
    watcher.vfs.write_yaml = AsyncMock(side_effect=OSError("disk full"))  # type: ignore[method-assign]

    with caplog.at_level(logging.WARNING):
        await run_keep(watcher)

    assert (tmp_path / "dest" / "a.fits").exists()
    assert watcher._retry == {}
    assert "Could not write state file" in caplog.text


@pytest.mark.asyncio
async def test_keep_needs_local_watchpath() -> None:
    watcher = ImageWatcher(
        watchpath="/watch/", destinations=["/dest/"], keep=True, comm=DummyComm(), vfs=MagicMock(spec=VirtualFileSystem)
    )
    watcher._vfs.local_path = AsyncMock(side_effect=ValueError("Given path /watch/ is not a local path."))
    watcher._comm.register_event = AsyncMock()  # type: ignore[union-attr]

    with pytest.raises(ValueError, match="not a local path"):
        await watcher.open()


def test_keep_state_file_path() -> None:
    watcher = make_watcher()
    assert watcher._state_file == "/pyobs/modules/module/imagewatcher.yaml"
    watcher._device_name = None
    assert watcher._state_file == "/pyobs/modules/imagewatcher/imagewatcher.yaml"
