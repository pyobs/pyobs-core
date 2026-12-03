"""Own capabilities and event features must survive an XMPP reconnect (#1115).

Every reconnect replaces the XmppClient, so the event/capability disco features that were only
added to the old client once (in _register_events() and _set_capabilities()) have to be added
again, and the module's own capabilities must not be wiped on disconnect.

Pure unit tests: no network, no live ejabberd.
"""

from __future__ import annotations

import dataclasses
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from pyobs.comm.xmpp.xmppcomm import XmppComm
from pyobs.events import GoodWeatherEvent, ModuleClosedEvent, TaskStartedEvent
from pyobs.interfaces import ICooling


def _make_fake_xmpp() -> MagicMock:
    xmpp = MagicMock()
    xmpp.kicked_by_conflict = False
    xmpp.connect = AsyncMock()
    xmpp.wait_connect = AsyncMock(return_value=True)
    xmpp.plugin = {
        "xep_0030": SimpleNamespace(add_feature=MagicMock(), set_node_handler=MagicMock()),
        "xep_0115": SimpleNamespace(update_caps=MagicMock(name="update_caps")),
        "feature_mechanisms": SimpleNamespace(),
    }
    return xmpp


def _features(xmpp: MagicMock) -> set[str]:
    return {c.args[0] for c in xmpp.plugin["xep_0030"].add_feature.call_args_list}


def _comm_with_state() -> XmppComm:
    comm = XmppComm(jid="user@example.com")
    comm._capabilities[ICooling] = object()
    comm._events_sent.add(GoodWeatherEvent)
    comm._events_subscribed.add(TaskStartedEvent)
    return comm


@pytest.mark.asyncio
async def test_disconnected_keeps_own_capabilities() -> None:
    comm = _comm_with_state()
    comm._xmpp = _make_fake_xmpp()
    with patch.object(comm, "_reconnect", new=AsyncMock()):
        comm._disconnected(None, client=comm._xmpp)
    assert ICooling in comm._capabilities


@pytest.mark.asyncio
async def test_add_own_features_readvertises_events_and_capabilities() -> None:
    comm = _comm_with_state()
    assert ModuleClosedEvent.local  # sanity check for the local-event exclusion below
    comm._events_sent.add(ModuleClosedEvent)
    comm._xmpp = _make_fake_xmpp()

    comm._add_own_features()

    assert _features(comm._xmpp) == {
        f"urn:pyobs:event:{GoodWeatherEvent.__name__}:{GoodWeatherEvent.version}",
        f"urn:pyobs:event:{TaskStartedEvent.__name__}:{TaskStartedEvent.version}",
        f"urn:pyobs:capabilities:{ICooling.__name__}:{ICooling.version}",
    }


@pytest.mark.asyncio
async def test_connect_readvertises_on_new_client_and_updates_caps() -> None:
    comm = _comm_with_state()
    new_xmpp = _make_fake_xmpp()

    with (
        patch("pyobs.comm.xmpp.xmppcomm.XmppClient", return_value=new_xmpp),
        patch("pyobs.comm.xmpp.xmppcomm.RPC"),
        patch("pyobs.comm.xmpp.xmppcomm.asyncio.sleep", new=AsyncMock()),
        patch.object(comm, "_safe_send", new=AsyncMock()) as safe_send,
    ):
        await comm._connect()

    assert f"urn:pyobs:capabilities:{ICooling.__name__}:{ICooling.version}" in _features(new_xmpp)
    assert f"urn:pyobs:event:{GoodWeatherEvent.__name__}:{GoodWeatherEvent.version}" in _features(new_xmpp)
    safe_send.assert_awaited_once_with(new_xmpp.plugin["xep_0115"].update_caps)


@dataclasses.dataclass
class _Caps:
    modes: list[str]


@pytest.mark.asyncio
async def test_disco_info_has_capabilities_after_reconnect() -> None:
    """The scenario from #1115: disconnect, reconnect, then query disco#info."""
    comm = _comm_with_state()
    comm._capabilities[ICooling] = _Caps(modes=["a"])
    old_xmpp = _make_fake_xmpp()
    comm._xmpp = old_xmpp
    new_xmpp = _make_fake_xmpp()
    new_xmpp.plugin["xep_0030"].static = SimpleNamespace(get_info=MagicMock(return_value=None))

    with (
        patch("pyobs.comm.xmpp.xmppcomm.XmppClient", return_value=new_xmpp),
        patch("pyobs.comm.xmpp.xmppcomm.RPC"),
        patch("pyobs.comm.xmpp.xmppcomm.asyncio.sleep", new=AsyncMock()),
        patch.object(comm, "_safe_send", new=AsyncMock()),
    ):
        with patch.object(comm, "_reconnect", new=AsyncMock()):
            comm._disconnected(None, client=old_xmpp)
        assert comm.connected is False
        await comm._connect()
        assert comm.connected is True

    info = await comm._get_disco_info(None, None, None, None)
    ns = f"urn:pyobs:capabilities:{ICooling.__name__}:{ICooling.version}"
    assert [e.tag for e in info.xml if e.tag.endswith("}capabilities")] == [f"{{{ns}}}capabilities"]
    assert ns in _features(new_xmpp)
