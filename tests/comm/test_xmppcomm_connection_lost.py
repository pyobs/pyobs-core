"""A connection lost during login, or a missing roster, must not leave _connect() (and with it open()) hanging.

Pure unit tests: real XmppComm and XmppClient, but connect() is replaced, so no network and no live ejabberd.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Iterator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import slixmpp

from pyobs.comm.xmpp import xmppcomm
from pyobs.comm.xmpp.xmppclient import XmppClient
from pyobs.comm.xmpp.xmppcomm import XmppComm

Script = Callable[[XmppClient], None]


def _ok(client: XmppClient) -> None:
    client._auth(True)
    client.event("session_start", None)


def _lost_before_login(client: XmppClient) -> None:
    client.event("disconnected", None)


def _lost_after_login(client: XmppClient) -> None:
    client._auth(True)
    client.event("disconnected", None)


def _lost_after_session_start(client: XmppClient) -> None:
    _ok(client)
    asyncio.get_running_loop().call_later(0.01, client.event, "disconnected", None)


def _wrong_password(client: XmppClient) -> None:
    client.event("failed_all_auth", None)
    client.event("disconnected", None)


def _conflict(client: XmppClient) -> None:
    client._auth(True)
    client.event("stream_error", {"condition": "conflict", "text": "replaced"})
    client.event("disconnected", None)


class Server:
    """Plays one script per connection, the last one is repeated."""

    def __init__(self) -> None:
        self.scripts: list[Script] = [_ok]
        self.clients: list[XmppClient] = []
        self.roster = AsyncMock(return_value=None)

    async def connect(self, client: XmppClient) -> None:
        self.clients.append(client)
        self.scripts[min(len(self.clients), len(self.scripts)) - 1](client)


@pytest.fixture
def server() -> Iterator[Server]:
    server = Server()
    real_sleep = asyncio.sleep

    async def short_sleep(delay: float) -> None:
        await real_sleep(min(delay, 0.02))

    async def connect(self: XmppClient, host: str | None = None, port: int | None = None) -> None:
        await server.connect(self)

    with (
        patch.object(XmppClient, "connect", connect),
        patch.object(XmppClient, "get_roster", server.roster),
        patch.object(XmppClient, "send_presence", MagicMock()),
        patch.object(XmppComm, "_safe_send", AsyncMock()),
        patch.object(xmppcomm.asyncio, "sleep", short_sleep),
    ):
        yield server


def _make_comm() -> XmppComm:
    comm = XmppComm(jid="user@example.com", password="secret")
    comm._module = MagicMock()
    return comm


async def _connect(comm: XmppComm) -> None:
    await asyncio.wait_for(comm._connect(), timeout=5)


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [slixmpp.exceptions.IqTimeout(None), slixmpp.exceptions.IqError(slixmpp.Iq())])
async def test_connects_without_roster(server: Server, error: Exception, caplog: pytest.LogCaptureFixture) -> None:
    server.roster.side_effect = error
    comm = _make_comm()

    with caplog.at_level(logging.WARNING):
        await _connect(comm)

    assert comm.connected
    assert len(server.clients) == 1
    assert "Could not get roster" in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("lost", [_lost_before_login, _lost_after_login, _lost_after_session_start])
async def test_connection_lost_during_login_is_retried(server: Server, lost: Script) -> None:
    server.scripts = [lost, _ok]
    comm = _make_comm()

    with patch.object(comm, "_reconnect", new=MagicMock()) as reconnect:
        await _connect(comm)

    assert comm.connected
    assert comm._xmpp is server.clients[-1]
    assert len(server.clients) == 2
    reconnect.assert_not_called()  # no second reconnect in parallel


@pytest.mark.asyncio
async def test_lost_connections_do_not_count_as_failed_reconnects(server: Server) -> None:
    """While ejabberd restarts, it can drop more connections than _reconnect() allows attempts."""
    server.scripts = [_lost_before_login] * (2 * xmppcomm._RECONNECT_ATTEMPTS) + [_ok]
    comm = _make_comm()

    await asyncio.wait_for(comm._reconnect(), timeout=5)

    assert comm.connected
    comm._module.quit.assert_not_called()  # type: ignore[union-attr]


@pytest.mark.asyncio
async def test_connection_lost_after_login_reconnects_once(server: Server) -> None:
    comm = _make_comm()
    await _connect(comm)
    server.scripts = [_ok, _lost_after_login, _ok]

    server.clients[0].event("disconnected", None)
    assert not comm.connected
    for _ in range(100):
        await asyncio.sleep(0.02)
        if comm.connected:
            break
    await asyncio.sleep(0.1)  # time for a second reconnect, if there was one

    assert comm.connected
    assert len(server.clients) == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("script", [_wrong_password, _conflict])
async def test_rejected_login_is_not_retried(server: Server, script: Script) -> None:
    server.scripts = [script]
    comm = _make_comm()

    with pytest.raises(ConnectionError):
        await _connect(comm)

    assert not comm.connected
    assert len(server.clients) == 1


@pytest.mark.asyncio
async def test_closing_stops_the_retries(server: Server) -> None:
    server.scripts = [_lost_before_login]
    comm = _make_comm()
    comm._closing.set()

    await _connect(comm)

    assert not comm.connected
    assert len(server.clients) == 1


@pytest.mark.asyncio
async def test_roster_timeout_of_a_lost_connection_is_ignored(caplog: pytest.LogCaptureFixture) -> None:
    client = XmppClient("user@example.com", "secret")
    client._on_disconnected(None)

    with patch.object(client, "get_roster", AsyncMock(side_effect=slixmpp.exceptions.IqTimeout(None))):
        with caplog.at_level(logging.WARNING):
            await client.session_start(None)

    assert not client._connect_event.is_set()
    assert caplog.text == ""
