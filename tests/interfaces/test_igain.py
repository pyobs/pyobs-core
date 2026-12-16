"""Tests for IGain: the device index, GainCapabilities and the extended GainState."""

from __future__ import annotations

import dataclasses
from typing import Any
from unittest.mock import AsyncMock

import pytest

from pyobs.comm.xmpp.serializer import _dataclass_to_xml, _xml_to_dataclass
from pyobs.interfaces import GainCapabilities, GainDevice, GainState, IGain
from pyobs.modules.camera import DummyCamera


def make_camera() -> DummyCamera:
    camera = DummyCamera(readout_time=0)
    camera.comm.set_state = AsyncMock()
    return camera


def test_gain_state_without_gains_still_constructs() -> None:
    state = GainState(gain=10.0, offset=0.0)
    assert state.gains == []
    assert state.offsets == []


def test_capabilities_are_part_of_the_interface() -> None:
    assert IGain.capabilities is GainCapabilities
    assert IGain.version == 1  # additions do not change the version


@pytest.mark.asyncio
async def test_set_gain_defaults_to_device_0() -> None:
    camera = make_camera()
    await camera.set_gain(20.0)
    await camera.set_offset(5.0)
    await camera.set_gain(30.0, device=0)
    assert camera._gain == 30.0
    assert camera._gain_offset == 5.0


@pytest.mark.asyncio
async def test_unknown_device_raises_value_error() -> None:
    camera = make_camera()
    with pytest.raises(ValueError):
        await camera.set_gain(20.0, device=1)
    with pytest.raises(ValueError):
        await camera.set_offset(5.0, device=1)
    # nothing changed
    assert camera._gain == 10.0
    assert camera._gain_offset == 0.0


@pytest.mark.asyncio
async def test_implementer_without_device_argument_still_works() -> None:
    """A module written before the device argument keeps working for calls without a device."""

    class _OldGain(IGain):
        async def set_gain(self, gain: float, **kwargs: Any) -> None:
            self.gain = gain

        async def set_offset(self, offset: float, **kwargs: Any) -> None:
            self.offset = offset

    module = _OldGain()
    await module.set_gain(2.0)
    assert module.gain == 2.0


def test_capabilities_roundtrip() -> None:
    caps = GainCapabilities(devices=[GainDevice("high", [0.4, 2.8, 16.5]), GainDevice("low", [0.4, 2.8, 6.2])])
    restored = _xml_to_dataclass(_dataclass_to_xml(caps, tag="capabilities"), GainCapabilities)
    assert restored == caps
    assert restored.devices[1].label == "low"


def test_state_roundtrip_with_gains() -> None:
    state = GainState(gain=16.5, offset=15680.0, gains=[16.5, 2.8])
    restored = _xml_to_dataclass(_dataclass_to_xml(state), GainState)
    assert restored.gains == [16.5, 2.8]
    assert (restored.gain, restored.offset) == (16.5, 15680.0)


def test_state_roundtrip_with_offsets() -> None:
    state = GainState(gain=16.5, offset=15680.0, gains=[16.5, 2.8], offsets=[15680.0, 1200.0])
    restored = _xml_to_dataclass(_dataclass_to_xml(state), GainState)
    assert restored.offsets == [15680.0, 1200.0]
    assert (restored.gain, restored.offset, restored.gains) == (16.5, 15680.0, [16.5, 2.8])


def test_state_from_an_old_module_has_no_gains() -> None:
    @dataclasses.dataclass
    class OldGainState:
        gain: float
        offset: float

    xml = _dataclass_to_xml(OldGainState(gain=1.0, offset=2.0))
    restored = _xml_to_dataclass(xml, GainState)
    assert (restored.gain, restored.offset, restored.gains) == (1.0, 2.0, [])
    assert restored.offsets == []


def test_state_with_gains_read_by_an_old_client_ignores_them() -> None:
    @dataclasses.dataclass
    class OldGainState:
        gain: float
        offset: float

    xml = _dataclass_to_xml(GainState(gain=16.5, offset=1.0, gains=[16.5, 2.8]))
    restored = _xml_to_dataclass(xml, OldGainState)
    assert (restored.gain, restored.offset) == (16.5, 1.0)
