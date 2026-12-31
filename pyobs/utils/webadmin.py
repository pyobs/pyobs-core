from __future__ import annotations

from typing import Any
from urllib.parse import quote

import aiohttp

_TIMEOUT = 10.0


class WebAdminError(Exception):
    """pyobs-web-admin could not be reached or refused a request."""


class WebAdmin:
    """Starts and stops modules on a host through its pyobs-web-admin.

    Only needs a token that is limited to the modules in question, see HUB_CLIENTS in pyobs-web-admin.
    """

    def __init__(self, url: str, token: str):
        """Creates a new client.

        Args:
            url: Base URL of the web-admin on the host the modules run on.
            token: One of its HUB_CLIENTS tokens.
        """
        self._url = url.rstrip("/")
        self._token = token

    async def _request(self, method: str, module: str, action: str) -> dict[str, Any] | None:
        """Returns the answer, or None if there is no such module."""
        url = f"{self._url}/api/modules/{quote(module, safe='')}/{action}/"
        try:
            async with (
                aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=_TIMEOUT)) as session,
                # a redirect is its login page, and the token must not go anywhere else
                session.request(method, url, headers={"X-Hub-Token": self._token}, allow_redirects=False) as response,
            ):
                if response.status == 404:
                    return None
                if response.status in (301, 302, 401, 403):
                    raise WebAdminError(f"web-admin refused to {action} {module} (HTTP {response.status})")
                if response.status != 200:
                    raise WebAdminError(f"web-admin answered with HTTP {response.status}")
                data = await response.json()
        except (aiohttp.ClientError, TimeoutError, ValueError) as e:
            raise WebAdminError(f"web-admin is not reachable ({type(e).__name__})") from e
        if not isinstance(data, dict):
            raise WebAdminError("web-admin gave an unexpected answer")
        return data

    async def status(self, module: str) -> dict[str, Any] | None:
        """Status of a module as web-admin gives it, with at least "status". None if there is no such module."""
        data = await self._request("GET", module, "status")
        if data is not None and not isinstance(data.get("status"), str):
            raise WebAdminError("web-admin gave an unexpected answer")
        return data

    async def start(self, module: str) -> None:
        """Start a module. Returns before it is ready."""
        await self._action(module, "start")

    async def stop(self, module: str) -> None:
        """Stop a module. Returns before it is gone."""
        await self._action(module, "stop")

    async def _action(self, module: str, action: str) -> None:
        data = await self._request("POST", module, action)
        if data is None:
            raise WebAdminError(f"web-admin knows no module {module}")
        if data.get("success") is not True:
            raise WebAdminError(f"web-admin could not {action} {module}: {data.get('output') or 'no reason given'}")


__all__ = ["WebAdmin", "WebAdminError"]
