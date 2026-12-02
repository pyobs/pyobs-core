import asyncio
import logging
import time
from collections.abc import AsyncIterator
from typing import Any

import pytest
import pytest_asyncio

from pyobs.object import Object
from pyobs.utils.publisher import BufferedPublisher, Publisher


class Recorder(Publisher):
    """Records points; fails the first ``failures`` calls with ConnectionError, like a database that is down."""

    instances: list["Recorder"] = []

    def __init__(self, failures: int = 0, delay: float = 0.0, **kwargs: Any):
        Publisher.__init__(self, **kwargs)
        self.failures = failures
        self.delay = delay
        self.points: list[dict[str, Any]] = []
        self.closed = False
        Recorder.instances.append(self)

    async def __call__(self, **kwargs: Any) -> None:
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.failures > 0:
            self.failures -= 1
            raise ConnectionError("down")
        if kwargs.get("bad"):
            raise TypeError("unsupported field")
        self.points.append(kwargs)

    async def close(self) -> None:
        self.closed = True
        await Publisher.close(self)


async def drain(publisher: BufferedPublisher, timeout: float = 2.0) -> None:
    deadline = time.monotonic() + timeout
    while publisher.pending > 0:
        assert time.monotonic() < deadline, f"{publisher.pending} point(s) still queued"
        await asyncio.sleep(0.005)


@pytest_asyncio.fixture
async def opened() -> AsyncIterator[list[BufferedPublisher]]:
    """Publishers appended to the list are opened by the test and closed afterwards."""
    publishers: list[BufferedPublisher] = []
    yield publishers
    for p in publishers:
        await p.close()


async def open_buffered(opened: list[BufferedPublisher], inner: Publisher, **kwargs: Any) -> BufferedPublisher:
    p = BufferedPublisher(inner, **kwargs)
    await p.open()
    opened.append(p)
    return p


@pytest.mark.asyncio
async def test_retries_until_the_publisher_works_again(
    opened: list[BufferedPublisher], caplog: pytest.LogCaptureFixture
) -> None:
    inner = Recorder(failures=3)
    p = await open_buffered(opened, inner, retry_min=0.01, retry_max=0.02)
    with caplog.at_level(logging.INFO):
        await p(time="t0", a=1.0)
        await p(time="t1", a=2.0)
        await drain(p)
    assert inner.points == [{"time": "t0", "a": 1.0}, {"time": "t1", "a": 2.0}]
    assert p.failures == 3
    assert "works again" in caplog.text


@pytest.mark.asyncio
async def test_queue_drops_the_oldest() -> None:
    p = BufferedPublisher(Recorder(), max_queue=3)
    for i in range(5):
        await p(i=i)
    assert p.pending == 3
    assert [item["i"] for item in p._queue] == [2, 3, 4]


@pytest.mark.asyncio
async def test_call_does_not_wait_for_a_slow_publisher(opened: list[BufferedPublisher]) -> None:
    inner = Recorder(delay=0.3)
    p = await open_buffered(opened, inner)
    start = time.monotonic()
    await p(a=1.0)
    assert time.monotonic() - start < 0.05
    await drain(p)
    assert inner.points == [{"a": 1.0}]


@pytest.mark.asyncio
async def test_rejected_point_is_dropped(opened: list[BufferedPublisher]) -> None:
    inner = Recorder()
    p = await open_buffered(opened, inner, retry_min=0.01)
    await p(a=1.0, bad=True)
    await p(a=2.0)
    await drain(p)
    assert inner.points == [{"a": 2.0}]
    assert p.failures == 0


@pytest.mark.asyncio
async def test_call_copies_the_point(opened: list[BufferedPublisher]) -> None:
    inner = Recorder(delay=0.05)
    p = await open_buffered(opened, inner)
    point = {"a": 1.0}
    await p(**point)
    point["a"] = 2.0
    await drain(p)
    assert inner.points == [{"a": 1.0}]


@pytest.mark.asyncio
async def test_close_flushes_the_queue() -> None:
    inner = Recorder(delay=0.02)
    p = BufferedPublisher(inner, flush_timeout=2.0)
    await p.open()
    for i in range(3):
        await p(i=i)
    await p.close()
    assert [x["i"] for x in inner.points] == [0, 1, 2]
    assert inner.closed


@pytest.mark.asyncio
async def test_close_while_failing_doesnt_wait(caplog: pytest.LogCaptureFixture) -> None:
    inner = Recorder(failures=10**6)
    p = BufferedPublisher(inner, retry_min=10.0, retry_max=10.0, flush_timeout=5.0)
    await p.open()
    await p(a=1.0)
    deadline = time.monotonic() + 2.0
    while p.failures == 0:
        assert time.monotonic() < deadline
        await asyncio.sleep(0.005)

    start = time.monotonic()
    await p.close()
    assert time.monotonic() - start < 0.5
    assert "1 unwritten point(s)" in caplog.text
    assert inner.closed


@pytest.mark.asyncio
async def test_close_gives_up_after_flush_timeout() -> None:
    inner = Recorder(delay=1.0)
    p = BufferedPublisher(inner, flush_timeout=0.1)
    await p.open()
    await p(a=1.0)
    start = time.monotonic()
    await p.close()
    assert time.monotonic() - start < 0.5


@pytest.mark.asyncio
async def test_warns_once_when_not_opened(caplog: pytest.LogCaptureFixture) -> None:
    p = BufferedPublisher(Recorder())
    await p(a=1.0)
    await p(a=2.0)
    assert caplog.text.count("is not opened") == 1


def test_invalid_options() -> None:
    with pytest.raises(ValueError):
        BufferedPublisher(Recorder(), max_queue=0)
    with pytest.raises(ValueError):
        BufferedPublisher(Recorder(), retry_min=0)
    with pytest.raises(ValueError):
        BufferedPublisher(Recorder(), retry_min=5, retry_max=1)


@pytest.mark.asyncio
async def test_built_from_config_and_opened_with_its_parent() -> None:
    Recorder.instances.clear()
    parent = Object()
    p = parent.add_child_object(
        {
            "class": "pyobs.utils.publisher.BufferedPublisher",
            "publisher": {"class": f"{__name__}.Recorder"},
        },
        Publisher,
    )
    assert isinstance(p, BufferedPublisher)
    await parent.open()
    await p(time="t0", seeing=1.2)
    await drain(p)
    await parent.close()

    (inner,) = Recorder.instances
    assert inner.points == [{"time": "t0", "seeing": 1.2}]
    assert inner.closed
