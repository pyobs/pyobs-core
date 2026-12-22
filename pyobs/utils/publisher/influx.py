from __future__ import annotations

import asyncio
import datetime
import logging
import numbers
from typing import TYPE_CHECKING, Any

from astropy.time import Time

from .publisher import Publisher

if TYPE_CHECKING:
    from influxdb_client import Point

log = logging.getLogger(__name__)

# HTTP status codes from InfluxDB that won't go away by retrying the same point (e.g. a field type conflict)
PERMANENT_STATUS = (400, 422)


class InfluxPublisher(Publisher):
    """Writes one point per call to InfluxDB, with the keyword arguments as fields.

    The keyword ``time`` is not written as a field but used as the time of the point: an astropy ``Time``, a
    ``datetime`` (naive is UTC) or a string astropy can parse, e.g. ``Time.isot``. Without it, the server sets the
    time. ``None`` values are skipped, ``bool`` and ``str`` are written as they are, all other numbers as ``float``
    (InfluxDB rejects an int for a field that has floats). Anything else raises ``TypeError``.

    Each call writes synchronously in a worker thread and raises if the write fails. Wrap it in a
    :class:`~pyobs.utils.publisher.BufferedPublisher` so that a slow or unreachable InfluxDB doesn't block or fail the
    caller. A rejected point (HTTP 400 or 422) raises ``ValueError``, which ``BufferedPublisher`` drops instead of
    retrying.

    Needs ``influxdb-client`` (``pyobs-core[influx]`` or ``[full]``).
    """

    def __init__(
        self,
        url: str,
        org: str,
        bucket: str,
        token: str,
        measurement: str,
        timeout: float = 10.0,
        fields: list[str] | None = None,
        **kwargs: Any,
    ):
        """Initialize new InfluxDB publisher.

        Args:
            url: URL of the InfluxDB server.
            org: Organization.
            bucket: Bucket to write to.
            token: API token with write access to the bucket.
            measurement: Name of the measurement.
            timeout: Timeout for each write in seconds.
            fields: Names of the keywords to write as fields; all others are ignored. ``time`` is always used.
                Without it, all keywords are written.
        """
        Publisher.__init__(self, **kwargs)

        try:
            from influxdb_client import InfluxDBClient
        except ImportError as e:
            raise ImportError(
                "InfluxPublisher needs influxdb-client: install pyobs-core[influx] or pip install influxdb-client."
            ) from e

        self._org = org
        self._bucket = bucket
        self._measurement = measurement
        self._fields = None if fields is None else set(fields)
        # doesn't connect yet
        self._client = InfluxDBClient(url=url, token=token, org=org, timeout=int(timeout * 1000))

    async def close(self) -> None:
        """Close the client."""
        await asyncio.to_thread(self._client.close)
        await Publisher.close(self)

    async def __call__(self, **kwargs: Any) -> None:
        """Write one point.

        Args:
            **kwargs: Fields to write, plus ``time`` for the time of the point.

        Raises:
            TypeError: A field has an unsupported type.
            ValueError: ``time`` can't be parsed, or InfluxDB rejected the point (HTTP 400/422).
        """
        point = self._point(kwargs)
        if point is None:
            log.debug("No fields to write, skipping point.")
            return
        await asyncio.to_thread(self._write, point)

    def _point(self, kwargs: dict[str, Any]) -> Point | None:
        from influxdb_client import Point

        point = Point(self._measurement)
        n_fields = 0
        for name, value in kwargs.items():
            if name == "time":
                if value is not None:
                    point.time(_to_datetime(value))
            elif value is None or (self._fields is not None and name not in self._fields):
                continue
            elif isinstance(value, bool | str):
                point.field(name, value)
                n_fields += 1
            elif isinstance(value, numbers.Real):
                point.field(name, float(value))
                n_fields += 1
            else:
                raise TypeError(f"Field {name} has unsupported type {type(value).__name__}.")
        return point if n_fields > 0 else None

    def _write(self, point: Point) -> None:
        from influxdb_client.client.write_api import SYNCHRONOUS
        from influxdb_client.rest import ApiException

        try:
            with self._client.write_api(write_options=SYNCHRONOUS) as write_api:
                write_api.write(bucket=self._bucket, org=self._org, record=point)
        except ApiException as e:
            if e.status in PERMANENT_STATUS:
                raise ValueError(f"InfluxDB rejected the point (HTTP {e.status}): {e.reason}") from e
            raise


def _to_datetime(value: Any) -> datetime.datetime:
    """Convert the ``time`` keyword to an aware UTC datetime."""
    if isinstance(value, datetime.datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=datetime.UTC)
    if isinstance(value, Time):
        t = value
    elif isinstance(value, str):
        try:
            t = Time(value, scale="utc")
        except ValueError as e:
            raise ValueError(f"Can't parse time {value!r}.") from e
    else:
        raise ValueError(f"Unsupported type for time: {type(value).__name__}.")
    return t.utc.to_datetime(timezone=datetime.UTC)


__all__ = ["InfluxPublisher"]
