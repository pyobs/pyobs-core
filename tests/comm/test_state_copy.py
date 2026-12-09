"""Tests for the copy of published state that the control socket reads (see
specs/plans/2026-12-09-module-state-via-control-socket.md)."""

from __future__ import annotations

import json
import time
from typing import Any

import pytest

from pyobs.comm.dummy import DummyComm
from pyobs.interfaces import IMotion, IReady, MotionState, ReadyState
from pyobs.modules import Module, MultiModule
from pyobs.utils.enums import MotionStatus


@pytest.mark.asyncio
async def test_set_state_keeps_a_json_copy_with_its_time() -> None:
    comm = DummyComm()
    before = time.time()
    await comm.set_state(IMotion, MotionState(status=MotionStatus.PARKED))

    updated, state = comm.state_copies()["IMotion"]
    assert before <= updated <= time.time()
    assert state["status"] == "parked"
    json.dumps(state, allow_nan=False)


@pytest.mark.asyncio
async def test_the_last_state_wins_and_the_copies_are_independent() -> None:
    comm = DummyComm()
    await comm.set_state(IMotion, MotionState(status=MotionStatus.PARKED))
    snapshot = comm.state_copies()
    await comm.set_state(IMotion, MotionState(status=MotionStatus.IDLE))
    await comm.set_state(IReady, ReadyState(ready=True))

    assert snapshot["IMotion"][1]["status"] == "parked"
    assert comm.state_copies()["IMotion"][1]["status"] == "idle"
    assert comm.state_copies()["IReady"][1]["ready"] is True


@pytest.mark.asyncio
async def test_a_state_that_cannot_be_copied_still_gets_published(monkeypatch, caplog) -> None:
    published: list[Any] = []

    class Comm(DummyComm):
        async def _set_state(self, interface, state) -> None:
            published.append(state)

    def broken(value: Any) -> Any:
        raise RuntimeError("no")

    monkeypatch.setattr("pyobs.comm.comm.to_json", broken)
    comm = Comm()
    state = MotionState(status=MotionStatus.PARKED)
    await comm.set_state(IMotion, state)

    assert published == [state]
    assert comm.state_copies() == {}
    assert "Could not make a copy" in caplog.text


@pytest.mark.asyncio
async def test_module_control_state_with_and_without_filter() -> None:
    module = Module(comm={"class": "pyobs.comm.dummy.DummyComm", "name": "roof"})
    await module.comm.set_state(IMotion, MotionState(status=MotionStatus.PARKED))
    await module.comm.set_state(IReady, ReadyState(ready=True))

    [entry] = module.control_state()
    assert entry["name"] == "roof"
    assert set(entry["states"]) == {"IMotion", "IReady"}
    assert set(entry["updated"]) == {"IMotion", "IReady"}

    [filtered] = module.control_state(["IMotion"])
    assert set(filtered["states"]) == {"IMotion"}
    assert set(filtered["updated"]) == {"IMotion"}
    assert filtered["interfaces"] == entry["interfaces"]

    assert module.control_state([])[0]["states"] == {}
    json.dumps(entry, allow_nan=False)


@pytest.mark.asyncio
async def test_multi_module_lists_every_sub_module() -> None:
    sub = {"class": "pyobs.modules.Module", "comm": {"class": "pyobs.comm.dummy.DummyComm"}}
    multi = MultiModule(
        modules={"a": {**sub, "comm": {**sub["comm"], "name": "a"}}, "b": {**sub, "comm": {**sub["comm"], "name": "b"}}}
    )
    await multi._modules["a"].comm.set_state(IReady, ReadyState(ready=True))

    entries = multi.control_state(["IReady"])
    assert [e["name"] for e in entries] == ["a", "b"]
    assert set(entries[0]["states"]) == {"IReady"}
    assert entries[1]["states"] == {}
