import asyncio
import logging
from collections.abc import Iterable
from typing import Any

import slixmpp
import slixmpp.exceptions
import slixmpp.xmlstream

from pyobs.comm.xmpp.xep_0009.rpc import XEP_0009
from pyobs.comm.xmpp.xep_0009_timeout import XEP_0009_timeout

log = logging.getLogger(__name__)


class XmppClient(slixmpp.ClientXMPP):
    """XMPP client for pyobs."""

    def __init__(
        self,
        jid: str,
        password: str,
        ping_interval: float = 300.0,
        ping_timeout: float = 30.0,
        **kwargs: Any,
    ):
        """Create a new XMPP client.

        An XmppClient handles the actual XMPP communication for the XmppComm module.

        Args:
            jid: Connect to the XMPP server with the given JID.
            password: Password to use for connection.
            ping_interval: Seconds between XEP-0199 keepalive pings.
            ping_timeout: Seconds to wait for a ping reply before treating the connection as
                dead and reconnecting. If the server-side shaper can delay an IQ reply by more
                than this, keepalive pings misfire as false disconnects -- raise this to be more
                tolerant of a throttled/slow server instead of only tolerating a genuinely dead
                connection.
        """

        slixmpp.ClientXMPP.__init__(self, jid, password, **kwargs)

        # stuff
        self._connect_event = asyncio.Event()
        self._auth_event = asyncio.Event()
        self._auth_success = False
        self._connection_lost = False
        self._jid_conflict = False
        self._conflict_reason: str | None = None

        # failed connection attempts since the last successful one -- see _connection_failed()
        self._failed_connects = 0
        self._last_connect_error: str | None = None

        # module startup gating -- see send_presence()/mark_ready() below
        self._module_ready = False

        # auto-accept invitations
        self.auto_authorize = True

        # register plugins
        self.register_plugin("xep_0009", module=XEP_0009)  # RPC
        self.register_plugin("xep_0009_timeout", module=XEP_0009_timeout)  # RPC timeout
        self.register_plugin("xep_0030")  # Service Discovery
        self.register_plugin("xep_0045")  # Multi-User Chat
        self.register_plugin("xep_0060")  # PubSub
        self.register_plugin("xep_0115")  # Entity Capabilities
        self.register_plugin("xep_0199")  # XMPP Ping

        # tell the server the truth about channel binding, see _sasl_security()
        mechanisms = self.plugin["feature_mechanisms"]
        self._default_sasl_security = mechanisms.security_callback
        mechanisms.security_callback = self._sasl_security

        # enable keep alive pings
        self.plugin["xep_0199"].enable_keepalive(interval=ping_interval, timeout=ping_timeout)

        # handle session_start and message events
        self.add_event_handler("session_start", self.session_start)
        self.add_event_handler("auth_success", lambda ev: self._auth(True))
        self.add_event_handler("failed_auth", lambda ev: self._auth(False))
        self.add_event_handler("failed_all_auth", self.failed_all_auth)
        self.add_event_handler("stream_error", self._stream_error)
        self.add_event_handler("connection_failed", self._connection_failed)
        self.add_event_handler("connected", self._connection_established)
        self.add_event_handler("disconnected", self._on_disconnected)

    def _sasl_security(self, values: Iterable[str]) -> dict[str, Any]:
        """Security settings for slixmpp's SASL mechanisms.

        If the server offers no SCRAM-*-PLUS, slixmpp always sends the SCRAM flag "y" ("I support
        channel binding, but you don't seem to"). Behind a TLS-terminating proxy, or without TLS,
        ejabberd can refuse that as a possible downgrade ("Authentication failed: not-authorized"),
        and the login only works with a weaker mechanism. The flag is also wrong if we have no
        binding data at all, e.g. with TLS 1.3, for which Python doesn't support channel binding.
        In that case, binding_proposed=True makes slixmpp send "n" ("not supported") instead. With
        binding data, "y" is kept, since it protects against downgrades.

        Args:
            values: Names of the requested settings.

        Returns:
            The settings.
        """
        result: dict[str, Any] = self._default_sasl_security(values)
        if "binding_proposed" in result:
            credentials = self.plugin["feature_mechanisms"].sasl_callback({"channel_binding"}, set())
            if not credentials.get("channel_binding"):
                result["binding_proposed"] = True
        return result

    def send_presence(self, *args: Any, **kwargs: Any) -> Any:
        """Override slixmpp's send_presence to hold back every presence broadcast -- the initial
        online announcement (session_start) as well as re-broadcasts triggered by capability
        updates (XmppComm._register_events) or lifecycle state changes (XmppComm._set_presence) --
        until mark_ready() fires. This keeps the module invisible to peers' online-discovery
        (_got_online/ModuleOpenedEvent) while it's still starting up, so peers never read
        capabilities that are still mid-publish. Calls made before mark_ready() are simply dropped;
        mark_ready() sends its own presence once, which is enough to announce the module (any
        entity-capabilities hash update from a dropped call in the meantime is still picked up,
        since update_caps() itself isn't gated).
        """
        if not self._module_ready:
            return None
        return super().send_presence(*args, **kwargs)

    def mark_ready(self) -> None:
        """Allow send_presence() to actually transmit from here on -- called either once the owning
        Module first reaches ModuleState.READY (on the live, already-connected client: announce
        immediately), or by XmppComm._connect() on a freshly created client for a reconnect after
        the module was already READY (not connected yet -- session_start() will send presence as
        soon as it fires, now that gating allows it). No-op if already marked ready."""
        if self._module_ready:
            return
        self._module_ready = True
        if self._connect_event.is_set():
            self.send_presence()

    def reconnect(self, wait: int | float = 2.0, reason: str = "Reconnecting") -> Any:
        """Disconnect only, instead of slixmpp's default reconnect-in-place.

        xep_0199's keepalive calls this on ping timeout. slixmpp's own
        implementation would reconnect this same client object, while
        XmppComm's "disconnected" handler independently spins up a brand-new
        XmppClient. The two then fight over the same JID resource, each
        kicking the other off the server ("replaced by new connection"),
        forever. Leaving reconnection solely to XmppComm avoids that.
        """
        return self.disconnect(0.0, reason=reason)

    def _stream_error(self, error: Any) -> None:
        """Called when the server sends a <stream:error/>, e.g. when this connection gets
        kicked because another session took over the same JID/resource.

        Args:
            error: The stream error stanza.
        """
        if error["condition"] == "conflict":
            self._jid_conflict = True
            self._conflict_reason = error["text"] or None

    @property
    def kicked_by_conflict(self) -> bool:
        """Whether this client was (or is being) kicked because another session connected
        with the same JID, rather than disconnecting for some other reason."""
        return self._jid_conflict

    @property
    def auth_failed(self) -> bool:
        """Whether the server rejected all authentication attempts."""
        return self._auth_event.is_set() and not self._auth_success

    @property
    def alive(self) -> bool:
        """Whether this client has not lost its connection. Every client is used for a single connection
        only, so once this is False, it stays so, and XmppComm needs to create a new client."""
        return not self._connection_lost

    def _on_disconnected(self, event: Any) -> None:
        """The TCP connection is gone, so wait_connect() must not wait for it any longer."""
        self._connection_lost = True

    @property
    def conflict_reason(self) -> str | None:
        """Human-readable reason text sent alongside the conflict stream error, if any."""
        return self._conflict_reason

    async def wait_connect(self) -> bool:
        """Wait for client to connect.

        Returns:
            Success or not. If not, and neither auth_failed nor kicked_by_conflict is set, the connection
            was lost before the session was set up.
        """

        # wait for auth and check
        while not self._auth_event.is_set():
            if not self.alive:
                return False
            await asyncio.sleep(0.1)
        if not self._auth_success:
            log.error("Invalid credentials for connecting to XMPP server.")
            return False

        # wait for final connect
        while not self._connect_event.is_set():
            if self._jid_conflict:
                log.error("Another user is already connected with the same JID.")
                return False
            if not self.alive:
                return False
            await asyncio.sleep(0.1)

        # connected
        return True

    async def session_start(self, event: Any) -> None:
        """Session start event.

        Args:
            event: The event sent at session start.
        """
        log.info("Connected to server.")

        # send presence and get roster
        self.send_presence()
        try:
            await self.get_roster()
        except (slixmpp.exceptions.IqError, slixmpp.exceptions.IqTimeout) as e:
            if not self.alive:
                # no answer, because the connection is gone, and XmppComm already uses a new client
                return
            # we don't use the roster ourselves, so don't let the login hang without it
            reason = "timeout" if isinstance(e, slixmpp.exceptions.IqTimeout) else e.condition
            log.warning("Could not get roster (%s), continuing without it.", reason)

        # send connected event
        self._connect_event.set()

    def _auth(self, success: bool) -> None:
        """Called after authentication.

        Args:
            success: Whether the authentication was successful.
        """
        # store and fire
        if success:
            self._auth_success = True
            self._auth_event.set()

    def failed_all_auth(self, event: Any) -> None:
        log.error("All authentication attempts failed.")
        self._auth_success = False
        self._auth_event.set()

    def _connection_failed(self, error: Any) -> None:
        """A TCP/TLS connection attempt failed (server down, wrong host, no DNS record).

        slixmpp only logs this at debug level and keeps retrying with backoff, so without this
        a module that can't reach its server would wait in wait_connect() without saying
        anything. Log the first failure, every change of reason, and every 10th repeat, so a
        long outage doesn't flood the log.
        """
        self._failed_connects += 1
        reason = str(error)
        if self._failed_connects == 1 or reason != self._last_connect_error or self._failed_connects % 10 == 0:
            log.warning("Could not connect to XMPP server (attempt %d, retrying): %s", self._failed_connects, reason)
        self._last_connect_error = reason

    def _connection_established(self, event: Any) -> None:
        """TCP/TLS connection is up, reset the failure count from _connection_failed()."""
        if self._failed_connects > 0:
            log.info("Connected to XMPP server after %d failed attempts.", self._failed_connects)
        self._failed_connects = 0
        self._last_connect_error = None


__all__ = ["XmppClient"]
