"""Event disco features are removed again when an event is no longer subscribed (#1153).

_register_events() advertises a urn:pyobs:event: feature per event; _unregister_events() has to
take it back (unless the event is still sent) and announce the changed caps hash.

Pure unit tests: no network, no live ejabberd.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from pyobs.comm.xmpp.xmppcomm import XmppComm
from pyobs.events import GoodWeatherEvent, ModuleClosedEvent, TaskStartedEvent


def _feature(ev: type) -> str:
    return f"urn:pyobs:event:{ev.__name__}:{ev.version}"


def _make_comm() -> tuple[XmppComm, MagicMock, AsyncMock]:
    comm = XmppComm(jid="user@example.com")
    xmpp = MagicMock()
    xmpp.plugin = {
        "xep_0030": SimpleNamespace(del_feature=MagicMock()),
        "xep_0115": SimpleNamespace(update_caps=MagicMock(name="update_caps")),
    }
    comm._xmpp = xmpp
    safe_send = AsyncMock()
    return comm, xmpp, safe_send


@pytest.mark.asyncio
async def test_unsubscribed_event_feature_is_removed_and_caps_updated() -> None:
    comm, xmpp, safe_send = _make_comm()
    with patch.object(comm, "_safe_send", new=safe_send):
        await comm._unregister_events([GoodWeatherEvent])

    xmpp.plugin["xep_0030"].del_feature.assert_called_once_with(feature=_feature(GoodWeatherEvent))
    safe_send.assert_awaited_once_with(xmpp.plugin["xep_0115"].update_caps)


@pytest.mark.asyncio
async def test_event_that_is_still_sent_keeps_its_feature() -> None:
    comm, xmpp, safe_send = _make_comm()
    comm._events_sent.add(GoodWeatherEvent)
    with patch.object(comm, "_safe_send", new=safe_send):
        await comm._unregister_events([GoodWeatherEvent])

    xmpp.plugin["xep_0030"].del_feature.assert_not_called()
    safe_send.assert_not_awaited()


@pytest.mark.asyncio
async def test_local_and_still_subscribed_events_are_skipped() -> None:
    comm, xmpp, safe_send = _make_comm()
    comm._events_subscribed.add(TaskStartedEvent)  # e.g. a second handler path still holds it
    with patch.object(comm, "_safe_send", new=safe_send):
        await comm._unregister_events([ModuleClosedEvent, TaskStartedEvent])

    xmpp.plugin["xep_0030"].del_feature.assert_not_called()
    safe_send.assert_not_awaited()


@pytest.mark.asyncio
async def test_unregister_event_removes_feature_of_last_handler() -> None:
    comm, xmpp, safe_send = _make_comm()
    handler = AsyncMock(return_value=True)
    comm._event_handlers[GoodWeatherEvent] = [handler]
    comm._events_subscribed.add(GoodWeatherEvent)

    with patch.object(comm, "_safe_send", new=safe_send):
        await comm.unregister_event(GoodWeatherEvent, handler)

    xmpp.plugin["xep_0030"].del_feature.assert_called_once_with(feature=_feature(GoodWeatherEvent))
    safe_send.assert_awaited_once_with(xmpp.plugin["xep_0115"].update_caps)
