"""Integration tests for XmppComm and Comm.wait_for_capabilities().

Requires a live ejabberd server, see test_xmpp_presence.py.
"""

from __future__ import annotations

import asyncio

import pytest

from pyobs.interfaces import IWindow, WindowCapabilities
from tests.integration.conftest import make_module

pytestmark = [pytest.mark.asyncio, pytest.mark.integration, pytest.mark.xmpp]


async def test_capabilities_without_own_presence(make_xmpp_comm, make_unopened_comm) -> None:
    """A module that is still starting hasn't sent its presence and doesn't see others, but must get capabilities,
    also if they are only published while it is waiting."""

    async def _run():
        waiter = make_unopened_comm("observer")
        make_module([], waiter)
        await make_xmpp_comm("observer", comm=waiter)

        source = make_unopened_comm("camera")
        make_module([IWindow], source)
        capabilities = WindowCapabilities(full_frame_x=0, full_frame_y=0, full_frame_width=100, full_frame_height=50)

        async def start() -> None:
            await asyncio.sleep(1)
            await make_xmpp_comm("camera", comm=source)
            await asyncio.sleep(1)
            await source.set_capabilities(IWindow, capabilities)

        task = asyncio.create_task(start())
        result = await waiter.wait_for_capabilities("camera", IWindow, timeout=20)
        await task

        assert result == capabilities
        assert "camera" not in waiter.clients

    await asyncio.wait_for(_run(), timeout=60)


async def test_timeout_without_module(make_xmpp_comm) -> None:
    comm = await make_xmpp_comm("observer")

    with pytest.raises(ValueError, match="No IWindow capabilities"):
        await asyncio.wait_for(comm.wait_for_capabilities("camera", IWindow, timeout=2), timeout=30)
