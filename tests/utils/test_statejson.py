"""Tests for the JSON form of interface states (see specs/plans/2026-12-09-module-state-via-control-socket.md)."""

from __future__ import annotations

import dataclasses
import enum
import json
import types
import typing
from typing import Annotated, Any

import numpy as np
import pytest

import pyobs.interfaces as interfaces
from pyobs.interfaces import MotionState
from pyobs.interfaces.IMotion import DeviceMotionStatus
from pyobs.interfaces.interface import Interface
from pyobs.utils.enums import MotionStatus
from pyobs.utils.statejson import to_json
from pyobs.utils.time import Time


def dummy(tp: Any) -> Any:
    """Some value of the given type, for filling a state."""
    origin = typing.get_origin(tp)
    if origin is Annotated:
        return dummy(typing.get_args(tp)[0])
    if origin in (typing.Union, types.UnionType):
        return None
    if origin is list:
        arg = typing.get_args(tp)[0]
        return [dummy(arg)] if dataclasses.is_dataclass(arg) else []
    if origin is dict:
        return {}
    if tp is bool:
        return True
    if tp is int:
        return 3
    if tp is float:
        return 1.5
    if tp is str:
        return "x"
    if tp is Time:
        return Time("2026-12-09T20:31:00")
    if isinstance(tp, type) and issubclass(tp, enum.Enum):
        return list(tp)[0]
    if dataclasses.is_dataclass(tp):
        return build(tp)
    raise AssertionError(f"No dummy value for {tp}")


def build(cls: type) -> Any:
    hints = typing.get_type_hints(cls, include_extras=True)
    kwargs = {
        f.name: dummy(hints[f.name])
        for f in dataclasses.fields(cls)
        if f.default is dataclasses.MISSING and f.default_factory is dataclasses.MISSING
    }
    return cls(**kwargs)


def all_states() -> list[tuple[str, type]]:
    found = []
    for name in dir(interfaces):
        cls = getattr(interfaces, name)
        if isinstance(cls, type) and issubclass(cls, Interface) and cls.has_own_state():
            if dataclasses.is_dataclass(cls.state):
                found.append((name, cls.state))
    return found


@pytest.mark.parametrize("name,state", all_states(), ids=[n for n, _ in all_states()])
def test_every_interface_state_is_valid_json(name: str, state: type) -> None:
    """Every state that an interface declares converts, and what comes out is strict JSON with the fields as keys."""
    result = to_json(build(state))
    json.dumps(result, allow_nan=False)
    assert set(result) == {f.name for f in dataclasses.fields(state)}


def test_there_are_states_to_test() -> None:
    assert len(all_states()) > 20


def test_motion_state() -> None:
    state = MotionState(
        status=MotionStatus.PARKED,
        devices=[DeviceMotionStatus(name="shutter", status=MotionStatus.IDLE)],
        time=Time("2026-12-09T20:31:00"),
    )
    assert to_json(state) == {
        "status": "parked",
        "devices": [{"name": "shutter", "status": "idle"}],
        "time": "2026-12-09T20:31:00.000",
    }


def test_time_is_utc() -> None:
    assert to_json(Time("2026-12-09T20:31:00.5")) == "2026-12-09T20:31:00.500"


def test_non_finite_floats_are_none() -> None:
    assert to_json({"a": float("nan"), "b": float("inf"), "c": 1.5}) == {"a": None, "b": None, "c": 1.5}


def test_numpy_scalars() -> None:
    result = to_json({"a": np.float64(1.5), "b": np.int32(3), "c": np.bool_(True)})
    assert result == {"a": 1.5, "b": 3, "c": True}
    assert type(result["a"]) is float and type(result["b"]) is int


def test_containers_and_unknown_values() -> None:
    assert to_json({1: (1, 2), "s": {3}, "o": object}) == {"1": [1, 2], "s": [3], "o": str(object)}


def test_enum_members_become_plain_strings() -> None:
    result = to_json(MotionStatus.PARKED)
    assert result == "parked" and type(result) is str
