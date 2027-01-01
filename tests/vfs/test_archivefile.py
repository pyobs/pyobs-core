from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from pyobs.vfs import ArchiveFile


def _make_session(status: int = 200, json: dict[str, Any] | None = None) -> MagicMock:
    response = MagicMock()
    response.status = status
    response.json = AsyncMock(return_value=json)
    response.__aenter__ = AsyncMock(return_value=response)
    response.__aexit__ = AsyncMock(return_value=False)
    session = MagicMock()
    session.post = MagicMock(return_value=response)
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=False)
    return session


async def _upload(session: MagicMock) -> None:
    with patch("aiohttp.ClientSession", return_value=session):
        async with ArchiveFile("img.fits", url="http://archive.example", token="tok") as f:
            await f.write(b"data")


@pytest.mark.asyncio
async def test_upload_is_a_single_post_with_token() -> None:
    session = _make_session(json={"created": 1})
    await _upload(session)

    session.get.assert_not_called()
    session.post.assert_called_once()
    args, kwargs = session.post.call_args
    assert args[0] == "http://archive.example/frames/create/"
    assert kwargs["headers"] == {"Authorization": "Token tok"}


@pytest.mark.asyncio
async def test_upload_raises_on_non_200() -> None:
    with pytest.raises(ValueError, match="403"):
        await _upload(_make_session(status=403))


@pytest.mark.asyncio
async def test_upload_raises_when_nothing_created() -> None:
    with pytest.raises(ValueError, match="bad file"):
        await _upload(_make_session(json={"created": 0, "errors": ["bad file"]}))
