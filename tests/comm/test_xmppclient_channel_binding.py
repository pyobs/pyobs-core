"""XmppClient only claims channel binding support in SCRAM if it has binding data.

Pure unit tests: no network, no live ejabberd.
"""

from __future__ import annotations

import pytest
from slixmpp.util import sasl

from pyobs.comm.xmpp.xmppclient import XmppClient


def _first_message(binding: bytes | None, offered: set[str]) -> bytes:
    """Return the first SCRAM message for the given binding data and offered mechanisms."""
    client = XmppClient("user@example.com", "secret")
    mechanisms = client.plugin["feature_mechanisms"]
    mechanisms.unencrypted_scram = True
    mechanisms.mech_list = offered

    default_credentials = mechanisms.sasl_callback

    def credentials(required, optional):
        result = default_credentials(required, optional)
        if "channel_binding" in result:
            result["channel_binding"] = binding
        return result

    mechanisms.sasl_callback = credentials

    # there is no socket here, so slixmpp can't read the TLS version from it
    default_security = client._default_sasl_security
    client._default_sasl_security = lambda values: default_security(values) | {"tls_version": "TLSv1.2"}

    return sasl.choose(offered, mechanisms.sasl_callback, mechanisms.security_callback).process()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "binding, offered, flag",
    [
        (None, {"SCRAM-SHA-256"}, b"n,,"),
        (b"data", {"SCRAM-SHA-256"}, b"y,,"),
        (b"data", {"SCRAM-SHA-256", "SCRAM-SHA-256-PLUS"}, b"p=tls-unique,,"),
    ],
)
async def test_channel_binding_flag(binding, offered, flag) -> None:
    assert _first_message(binding, offered).startswith(flag)
