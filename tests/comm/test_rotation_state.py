"""RotationState over the XMPP state serializer: the optional mechanical position (derotator support)."""

from __future__ import annotations

import dataclasses

import pytest
from slixmpp.xmlstream import ET

from pyobs.comm.xmpp.serializer import _dataclass_to_xml, _xml_to_dataclass
from pyobs.interfaces import RotationState

NS = "urn:test:rotation"


def test_roundtrip_with_position() -> None:
    state = RotationState(rotation=12.5, position=-116.4)
    result = _xml_to_dataclass(_dataclass_to_xml(state, NS), RotationState)
    assert result.rotation == pytest.approx(12.5)
    assert result.position == pytest.approx(-116.4)


def test_roundtrip_without_position() -> None:
    state = RotationState(rotation=3.0)
    result = _xml_to_dataclass(_dataclass_to_xml(state, NS), RotationState)
    assert result.rotation == pytest.approx(3.0)
    assert result.position is None


def test_old_client_ignores_position() -> None:
    """A client with the old RotationState (no position field) still decodes the new payload."""

    @dataclasses.dataclass
    class OldRotationState:
        rotation: float

    xml = _dataclass_to_xml(RotationState(rotation=1.0, position=2.0), NS)
    result = _xml_to_dataclass(xml, OldRotationState)
    assert result.rotation == pytest.approx(1.0)


def test_new_client_decodes_old_payload() -> None:
    """A payload from an old module (no position element) decodes with position None."""
    xml = ET.Element(f"{{{NS}}}state")
    for child in _dataclass_to_xml(RotationState(rotation=7.0), NS):
        if child.tag != "position":
            xml.append(child)
    assert xml.find("position") is None
    result = _xml_to_dataclass(xml, RotationState)
    assert result.rotation == pytest.approx(7.0)
    assert result.position is None
