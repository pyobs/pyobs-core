"""A bad password makes XmppComm fail instead of hanging or ending the process without an error.

Pure unit tests: no network, no live ejabberd.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from pyobs.comm.xmpp import xmppcomm
from pyobs.comm.xmpp.xmppcomm import XmppComm


@pytest.mark.asyncio
@pytest.mark.parametrize("password", [None, 12345])
async def test_password_must_be_a_string(password) -> None:
    with pytest.raises(ValueError, match="password must be a string"):
        XmppComm(jid="user@example.com", password=password)


@pytest.mark.asyncio
async def test_connect_raises_if_login_fails() -> None:
    comm = XmppComm(jid="user@example.com", password="wrong")
    client = MagicMock()
    client.connect = AsyncMock()
    client.wait_connect = AsyncMock(return_value=False)

    with patch.object(xmppcomm, "XmppClient", return_value=client), patch.object(xmppcomm, "RPC"):
        with pytest.raises(ConnectionError, match="user@example.com"):
            await comm._connect()

    client.abort.assert_called_once()
    assert not comm.connected


@pytest.mark.asyncio
async def test_disconnect_after_failed_login_does_not_reconnect() -> None:
    comm = XmppComm(jid="user@example.com")
    client = MagicMock(auth_failed=True)
    comm._xmpp = client

    with patch.object(comm, "_reconnect", new=MagicMock()) as reconnect:
        comm._disconnected(None, client=client)

    reconnect.assert_not_called()
