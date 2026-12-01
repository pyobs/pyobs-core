from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import pytest

from pyobs.comm.comm import Comm
from pyobs.comm.xmpp.serializer import _event_schema_to_xml
from pyobs.events import EventFactory, NewBitmapEvent, NewDataEvent
from pyobs.utils.enums import ImageType
from pyobs.utils.time import Time


def test_properties() -> None:
    t = Time("2026-12-01T20:15:30.5", scale="utc")
    e = NewBitmapEvent("/cache/a.jpg", image_type=ImageType.OBJECT, obs_time=t, exptime=30)
    assert e.filename == "/cache/a.jpg"
    assert e.image_type == ImageType.OBJECT
    assert e.obs_time is not None and e.obs_time.isot == "2026-12-01T20:15:30.500"
    assert e.exptime == 30.0
    assert isinstance(e.exptime, float)


def test_defaults() -> None:
    e = NewBitmapEvent("/cache/a.jpg")
    assert e.image_type is None
    assert e.obs_time is None
    assert e.exptime is None
    assert e.data == {"filename": "/cache/a.jpg", "image_type": None, "obs_time": None, "exptime": None}


def test_obs_time_is_sent_as_utc() -> None:
    # a time in another scale is converted, so the wire value is always UTC
    t = Time("2026-12-01T20:15:30", scale="tai")
    e = NewBitmapEvent("a.jpg", obs_time=t)
    assert e.data["obs_time"] == t.utc.isot
    assert e.obs_time is not None and e.obs_time.scale == "utc"


@pytest.mark.parametrize(
    "kwargs",
    [
        {},
        {"image_type": ImageType.OBJECT, "obs_time": Time("2026-12-01T20:15:30", scale="utc"), "exptime": 1.5},
    ],
)
def test_roundtrip(kwargs) -> None:
    e = NewBitmapEvent("/cache/a.jpg", **kwargs)
    result = EventFactory.from_dict(e.to_json())
    assert isinstance(result, NewBitmapEvent)
    assert result.data == e.data
    assert result.uuid == e.uuid


def test_from_dict_ignores_unknown_keys() -> None:
    e = NewBitmapEvent.from_dict({"filename": "a.jpg", "future_field": 1})
    assert isinstance(e, NewBitmapEvent)
    assert e.filename == "a.jpg"


def test_from_dict_requires_filename() -> None:
    with pytest.raises(ValueError):
        NewBitmapEvent.from_dict({"obs_time": "2026-12-01T20:15:30"})


def test_from_dict_builds_subclass() -> None:
    class _PluginBitmap(NewBitmapEvent):
        pass

    assert isinstance(_PluginBitmap.from_dict({"filename": "a.jpg"}), _PluginBitmap)


def test_schema_lists_fields() -> None:
    root = _event_schema_to_xml(NewBitmapEvent)
    fields = {f.attrib["name"]: f.attrib["type"] for f in root.iter("field")}
    assert fields["filename"] == "string"
    assert fields["obs_time"] == "optional<datetime>"
    assert fields["exptime"] == "optional<float64>"
    assert "image_type" in fields


@pytest.mark.asyncio
async def test_not_delivered_to_new_data_event_handler() -> None:
    comm = Comm.__new__(Comm)
    comm._event_handlers = {}
    comm._event_handler_tasks = {}
    comm._events_sent = set()
    comm._events_subscribed = set()
    handler = AsyncMock(return_value=True)

    await comm.register_event(NewDataEvent, handler)
    comm._send_event_to_module(NewBitmapEvent("a.jpg"), "x")
    await asyncio.sleep(0)

    assert NewBitmapEvent not in comm._event_handlers
    handler.assert_not_called()
