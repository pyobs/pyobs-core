import logging

import pytest

from pyobs.comm.xmpp.xmppclient import XmppClient


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]


@pytest.mark.asyncio
async def test_connection_failed_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    client = XmppClient("user@example.com", "secret")
    with caplog.at_level(logging.INFO, logger="pyobs.comm.xmpp.xmppclient"):
        client.event("connection_failed", OSError("Connect call failed"))
    assert _warnings(caplog) == ["Could not connect to XMPP server (attempt 1, retrying): Connect call failed"]


@pytest.mark.asyncio
async def test_repeated_connection_failures_are_throttled(caplog: pytest.LogCaptureFixture) -> None:
    client = XmppClient("user@example.com", "secret")
    with caplog.at_level(logging.INFO, logger="pyobs.comm.xmpp.xmppclient"):
        for _ in range(10):
            client.event("connection_failed", OSError("refused"))
        client.event("connection_failed", "No DNS record available for example.com")
    assert [m.split(" (attempt ")[1].split(",")[0] for m in _warnings(caplog)] == ["1", "10", "11"]


@pytest.mark.asyncio
async def test_connect_resets_failure_count(caplog: pytest.LogCaptureFixture) -> None:
    client = XmppClient("user@example.com", "secret")
    with caplog.at_level(logging.INFO, logger="pyobs.comm.xmpp.xmppclient"):
        client.event("connection_failed", OSError("refused"))
        client.event("connected", None)
        client.event("connection_failed", OSError("refused"))
    assert "Connected to XMPP server after 1 failed attempts." in caplog.text
    assert len(_warnings(caplog)) == 2
