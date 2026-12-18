from __future__ import annotations

import pytest

from pyobs.comm.xmpp.serializer import _dataclass_to_xml, _xml_to_dataclass
from pyobs.interfaces import FlatFieldCapabilities, IFlatField

FUNCTIONS = [
    "exp(-0.9*(h+3.9))",
    {"clear": "exp(-0.9*(h+3.9))", "Sloan_g": "exp(-1.0*(h+4.0))"},
    {"1x1": "exp(-0.9*(h+3.9))", "2x2": "exp(-0.8*(h+4.0))"},
    {
        "1x1": {"clear": "exp(-1.2676*(h+4.7066))", "Sloan_g": "exp(-1.2964*(h+4.7083))"},
        "2x2": {"clear": "exp(-1.2514*(h+5.1743))", "Sloan_g": "exp(-1.2704*(h+5.1864))"},
    },
]


def test_iflatfield_has_capabilities() -> None:
    assert IFlatField.capabilities is FlatFieldCapabilities


@pytest.mark.parametrize("functions", FUNCTIONS)
def test_capabilities_survive_the_xmpp_serializer(functions: object) -> None:
    caps = FlatFieldCapabilities(functions=functions, min_exptime=0.5, max_exptime=5.0)  # type: ignore[arg-type]

    result = _xml_to_dataclass(_dataclass_to_xml(caps), FlatFieldCapabilities)

    assert result == caps
