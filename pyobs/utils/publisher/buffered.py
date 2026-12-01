from __future__ import annotations

import asyncio
import collections
import logging
from typing import Any

from .publisher import Publisher

log = logging.getLogger(__name__)


class BufferedPublisher(Publisher):
    """Queues points and writes them through another publisher in the background.

    A call only appends the point to a queue and returns at once; it never waits for I/O and never raises. A
    background task writes the queue in order. If a write fails, it is retried with exponential backoff
    (``retry_min`` doubling up to ``retry_max`` seconds) while newer points keep queueing; with more than
    ``max_queue`` points queued, the oldest is dropped. A point the inner publisher rejects with ``TypeError`` or
    ``ValueError`` (e.g. an unsupported field type, or a point InfluxDB refuses) is dropped instead of retried, so it
    can't block the queue.

    The queue is in memory: points still queued when the process ends are lost. On close, it waits up to
    ``flush_timeout`` seconds for the queue to drain, unless the last write failed.

    Like any publisher with a background task, it only writes after it has been opened, e.g. as a child object of
    a module (``add_child_object``).
    """

    def __init__(
        self,
        publisher: Publisher | dict[str, Any],
        max_queue: int = 10000,
        retry_min: float = 2.0,
        retry_max: float = 300.0,
        flush_timeout: float = 5.0,
        **kwargs: Any,
    ):
        """Initialize new buffered publisher.

        Args:
            publisher: Publisher to write through.
            max_queue: Maximum number of queued points; the oldest is dropped beyond that.
            retry_min: First retry delay in seconds after a failed write.
            retry_max: Maximum retry delay in seconds.
            flush_timeout: Time in seconds to wait for the queue to drain on close.
        """
        Publisher.__init__(self, **kwargs)

        if max_queue < 1:
            raise ValueError("max_queue must be at least 1.")
        if not 0 < retry_min <= retry_max:
            raise ValueError("Need 0 < retry_min <= retry_max.")

        self._publisher = self.add_child_object(publisher, Publisher)
        self._max_queue = max_queue
        self._retry_min = retry_min
        self._retry_max = retry_max
        self._flush_timeout = flush_timeout

        self._queue: collections.deque[dict[str, Any]] = collections.deque()
        self._wakeup = asyncio.Event()
        self._drained = asyncio.Event()
        self._drained.set()
        self._healthy = True
        self._warned_not_opened = False
        self.failures = 0

        self.add_background_task(self._worker, restart=True)

    @property
    def pending(self) -> int:
        """Number of queued points."""
        return len(self._queue)

    async def __call__(self, **kwargs: Any) -> None:
        """Queue a point.

        Args:
            **kwargs: Point to publish, passed on unchanged.
        """
        if not self.opened and not self._warned_not_opened:
            log.warning("%s is not opened: points queue, but aren't written.", type(self).__name__)
            self._warned_not_opened = True

        if len(self._queue) >= self._max_queue:
            self._queue.popleft()
            log.warning("Publisher queue full (%d), dropped the oldest point.", self._max_queue)
        self._queue.append(dict(kwargs))
        self._drained.clear()
        self._wakeup.set()

    async def _worker(self) -> None:
        """Write queued points forever."""
        delay = self._retry_min
        while True:
            if not self._queue:
                self._drained.set()
                self._wakeup.clear()
                await self._wakeup.wait()
                continue

            item = self._queue[0]
            try:
                await self._publisher(**item)
            except (TypeError, ValueError) as e:
                log.error("Point rejected, dropping it (%s: %s).", type(e).__name__, e)
                self._remove(item)
                continue
            except Exception as e:
                self.failures += 1
                self._healthy = False
                log.warning(
                    "Publishing failed (%s: %s); %d point(s) queued, retrying in %.0f s.",
                    type(e).__name__,
                    e,
                    len(self._queue),
                    delay,
                )
                await asyncio.sleep(delay)
                delay = min(delay * 2, self._retry_max)
                continue

            if not self._healthy:
                log.info("Publishing works again.")
                self._healthy = True
            delay = self._retry_min
            self._remove(item)

    def _remove(self, item: dict[str, Any]) -> None:
        # the point may have been dropped meanwhile if the queue overflowed
        if self._queue and self._queue[0] is item:
            self._queue.popleft()

    async def close(self) -> None:
        """Wait for the queue to drain (up to ``flush_timeout``), then close the inner publisher."""
        if self._queue:
            if self.opened and self._healthy:
                try:
                    await asyncio.wait_for(self._drained.wait(), self._flush_timeout)
                except TimeoutError:
                    pass
            if self._queue:
                log.warning("Closing with %d unwritten point(s), they are lost.", len(self._queue))

        # stop the worker before the inner publisher is closed, so it doesn't write through a closed client
        self._stop_background_tasks()
        await Publisher.close(self)


__all__ = ["BufferedPublisher"]
