"""Tests for the ICloudCover interface and its state dataclass."""

from __future__ import annotations

from pyobs.comm.xmpp.serializer import _dataclass_to_xml, _xml_to_dataclass
from pyobs.interfaces import CloudCoverState, ICloudCover, Interface
from pyobs.utils.time import Time


def test_has_own_state() -> None:
    assert ICloudCover.has_own_state() is True


def test_is_interface() -> None:
    assert issubclass(ICloudCover, Interface)
    assert "get_cloud_cover" in ICloudCover.__abstractmethods__


def test_state_defaults() -> None:
    state = CloudCoverState()
    assert state.total is None
    assert state.zenith is None
    assert state.sky_brightness is None
    assert state.extinction is None
    assert state.limiting_magnitude is None
    assert state.pipeline == ""


def test_state_roundtrip() -> None:
    ns = f"urn:pyobs:state:ICloudCover:{ICloudCover.version}"
    state = CloudCoverState(
        total=0.25, zenith=0.1, sky_brightness=21.3, extinction=0.2, limiting_magnitude=5.5, pipeline="night"
    )

    restored = _xml_to_dataclass(_dataclass_to_xml(state, ns), CloudCoverState)

    assert restored.total == 0.25
    assert restored.zenith == 0.1
    assert restored.sky_brightness == 21.3
    assert restored.extinction == 0.2
    assert restored.limiting_magnitude == 5.5
    assert restored.pipeline == "night"
    assert isinstance(restored.obs_time, Time)
    assert restored.obs_time.isot == state.obs_time.isot


def test_state_roundtrip_with_none_fields() -> None:
    ns = f"urn:pyobs:state:ICloudCover:{ICloudCover.version}"

    restored = _xml_to_dataclass(_dataclass_to_xml(CloudCoverState(total=0.5), ns), CloudCoverState)

    assert restored.total == 0.5
    assert restored.zenith is None
    assert restored.sky_brightness is None
    assert restored.extinction is None
    assert restored.limiting_magnitude is None
