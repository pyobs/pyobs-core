import datetime
from typing import Any
from unittest.mock import Mock

import numpy as np
import pytest
from astropy.time import Time

influxdb_client = pytest.importorskip("influxdb_client")

from influxdb_client.client.write_api import WriteApi  # noqa: E402
from influxdb_client.rest import ApiException  # noqa: E402

from pyobs.utils.publisher import InfluxPublisher, MultiPublisher  # noqa: E402

UTC = datetime.UTC
T0 = datetime.datetime(2026, 12, 1, 20, 0, 0, tzinfo=UTC)


@pytest.fixture
def write(monkeypatch: pytest.MonkeyPatch) -> Mock:
    mock = Mock()
    monkeypatch.setattr(WriteApi, "write", mock)
    return mock


def publisher(**kwargs: Any) -> InfluxPublisher:
    return InfluxPublisher(url="http://localhost:8086", org="org", bucket="bucket", token="t", **kwargs)


def record(write: Mock) -> Any:
    return write.call_args.kwargs["record"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "time",
    [
        "2026-12-01T20:00:00.000",
        Time("2026-12-01T20:00:00", scale="utc"),
        T0,
        T0.replace(tzinfo=None),  # naive is UTC
        T0.astimezone(datetime.timezone(datetime.timedelta(hours=2))),
    ],
)
async def test_time_is_the_point_time(write: Mock, time: Any) -> None:
    await publisher(measurement="m")(time=time, total=0.5)

    point = record(write)
    assert point._time == T0
    assert "time" not in point._fields
    assert write.call_args.kwargs["bucket"] == "bucket"
    assert write.call_args.kwargs["org"] == "org"


@pytest.mark.asyncio
async def test_no_time_leaves_it_to_the_server(write: Mock) -> None:
    await publisher(measurement="m")(total=0.5)
    assert record(write)._time is None


@pytest.mark.asyncio
async def test_unparseable_time_raises(write: Mock) -> None:
    with pytest.raises(ValueError):
        await publisher(measurement="m")(time="yesterday", total=0.5)
    write.assert_not_called()


@pytest.mark.asyncio
async def test_field_types(write: Mock) -> None:
    await publisher(measurement="sky")(time=T0, a=1, b=np.float32(0.5), c=None, d=True, e="clear", f=np.int64(3))

    point = record(write)
    assert point._name == "sky"
    assert point._fields == {"a": 1.0, "b": 0.5, "d": True, "e": "clear", "f": 3.0}
    assert type(point._fields["a"]) is float
    assert type(point._fields["f"]) is float


@pytest.mark.asyncio
async def test_unsupported_field_type_raises_before_writing(write: Mock) -> None:
    with pytest.raises(TypeError):
        await publisher(measurement="m")(time=T0, a=[1, 2])
    write.assert_not_called()


@pytest.mark.asyncio
async def test_nothing_to_write_skips_the_point(write: Mock) -> None:
    await publisher(measurement="m")(time=T0, a=None)
    write.assert_not_called()


@pytest.mark.asyncio
async def test_fields_limits_what_is_written(write: Mock) -> None:
    await publisher(measurement="m", fields=["seeing"])(time=T0, seeing=1.2, filter="clear", n_stars=10)

    point = record(write)
    assert point._fields == {"seeing": 1.2}
    assert point._time == T0


@pytest.mark.asyncio
async def test_fields_without_any_value_skips_the_point(write: Mock) -> None:
    await publisher(measurement="m", fields=["seeing"])(time=T0, seeing=None, filter="clear")
    write.assert_not_called()


@pytest.mark.parametrize("status", [400, 422])
@pytest.mark.asyncio
async def test_rejected_point_raises_value_error(write: Mock, status: int) -> None:
    write.side_effect = ApiException(status=status, reason="field type conflict")
    with pytest.raises(ValueError, match=str(status)):
        await publisher(measurement="m")(time=T0, a=1.0)


@pytest.mark.parametrize("status", [401, 500, 503])
@pytest.mark.asyncio
async def test_other_http_errors_pass_through(write: Mock, status: int) -> None:
    write.side_effect = ApiException(status=status, reason="nope")
    with pytest.raises(ApiException):
        await publisher(measurement="m")(time=T0, a=1.0)


def test_timeout_in_ms() -> None:
    assert publisher(measurement="m", timeout=2.5)._client.api_client.configuration.timeout == 2500


@pytest.mark.asyncio
async def test_built_from_config_in_multi_publisher(write: Mock) -> None:
    multi = MultiPublisher(
        publishers=[
            {
                "class": "pyobs.utils.publisher.InfluxPublisher",
                "url": "http://localhost:8086",
                "org": "org",
                "bucket": "bucket",
                "token": "t",
                "measurement": "seeing",
            }
        ]
    )
    await multi(time=T0, seeing=1.2)
    assert record(write)._fields == {"seeing": 1.2}
    await multi.close()
