"""An exception in _connect() during a reconnect is logged and retried, then the module quits (#1154).

Pure unit tests: no network, no live ejabberd.
"""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from pyobs.comm.xmpp import xmppcomm
from pyobs.comm.xmpp.xmppcomm import XmppComm


def _make_comm(connect: AsyncMock) -> XmppComm:
    comm = XmppComm(jid="user@example.com")
    comm._module = MagicMock()
    comm._connect = connect  # type: ignore[method-assign]
    return comm


@pytest.fixture(autouse=True)
def no_sleep():
    with patch.object(xmppcomm.asyncio, "sleep", new=AsyncMock()) as sleep:
        yield sleep


@pytest.mark.asyncio
async def test_reconnect_retries_and_logs_after_an_exception(caplog) -> None:
    connect = AsyncMock(side_effect=[RuntimeError("boom"), None])
    comm = _make_comm(connect)

    with caplog.at_level(logging.ERROR, logger=xmppcomm.log.name):
        await comm._reconnect()

    assert connect.await_count == 2
    assert "Reconnect attempt 1/5 failed" in caplog.text
    assert "boom" in caplog.text  # traceback is logged
    comm._module.quit.assert_not_called()  # type: ignore[union-attr]


@pytest.mark.asyncio
async def test_reconnect_quits_the_module_after_all_attempts_failed(caplog) -> None:
    connect = AsyncMock(side_effect=RuntimeError("boom"))
    comm = _make_comm(connect)

    with caplog.at_level(logging.ERROR, logger=xmppcomm.log.name):
        await comm._reconnect()

    assert connect.await_count == 5
    assert "giving up" in caplog.text
    comm._module.quit.assert_called_once()  # type: ignore[union-attr]


@pytest.mark.asyncio
async def test_reconnect_stops_when_the_comm_is_closing() -> None:
    connect = AsyncMock()
    comm = _make_comm(connect)
    comm._closing.set()

    await comm._reconnect()

    connect.assert_not_awaited()
    comm._module.quit.assert_not_called()  # type: ignore[union-attr]


@pytest.mark.asyncio
async def test_reconnect_without_module_gives_up_quietly() -> None:
    connect = AsyncMock(side_effect=RuntimeError("boom"))
    comm = _make_comm(connect)
    comm._module = None

    await comm._reconnect()

    assert connect.await_count == 5
