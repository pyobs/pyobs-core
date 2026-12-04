"""Tests for Comm.wait_for_capabilities()."""

from __future__ import annotations

import asyncio

import pytest

from pyobs.comm.comm import Comm
from pyobs.comm.local.localcomm import LocalComm
from pyobs.comm.local.localnetwork import LocalNetwork
from pyobs.interfaces import FiltersCapabilities, ICamera, IFilters


@pytest.fixture(autouse=True)
def reset_network():
    LocalNetwork._instance = None
    yield
    LocalNetwork._instance = None


@pytest.mark.asyncio
async def test_returns_published_capabilities() -> None:
    capabilities = FiltersCapabilities(filters=["V"])
    await LocalComm(name="filterwheel").set_capabilities(IFilters, capabilities)

    assert await LocalComm(name="forwarder").wait_for_capabilities("filterwheel", IFilters, timeout=1) == capabilities


@pytest.mark.asyncio
async def test_waits_for_module_and_capabilities() -> None:
    comm = LocalComm(name="forwarder")
    capabilities = FiltersCapabilities(filters=["V"])

    async def start() -> None:
        await asyncio.sleep(0.1)
        filterwheel = LocalComm(name="filterwheel")
        await asyncio.sleep(1.2)
        await filterwheel.set_capabilities(IFilters, capabilities)

    task = asyncio.create_task(start())
    assert await comm.wait_for_capabilities("filterwheel", IFilters, timeout=10) == capabilities
    await task


@pytest.mark.asyncio
async def test_timeout() -> None:
    with pytest.raises(ValueError, match='No IFilters capabilities from "filterwheel"'):
        await LocalComm(name="forwarder").wait_for_capabilities("filterwheel", IFilters, timeout=0.1)


@pytest.mark.asyncio
async def test_timeout_while_query_hangs() -> None:
    class HangingComm(Comm):
        async def _query_capabilities(self, module: str, interface: type) -> None:
            await asyncio.Event().wait()

    with pytest.raises(ValueError, match="after"):
        async with asyncio.timeout(5):
            await HangingComm().wait_for_capabilities("filterwheel", IFilters, timeout=0.1)


@pytest.mark.asyncio
async def test_interface_without_capabilities() -> None:
    with pytest.raises(ValueError, match="has no capabilities"):
        await LocalComm(name="forwarder").wait_for_capabilities("camera", ICamera)
