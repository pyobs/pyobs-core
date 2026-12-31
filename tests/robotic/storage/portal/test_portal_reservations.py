"""PortalTaskArchive: reservations of the telescope."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from pyobs.robotic.storage.portal.taskarchive import PortalTaskArchive
from pyobs.utils.http import InvalidResponseError
from pyobs.utils.time import Time

# as sent by the portal
DATA = {
    "id": 3,
    "start": "2027-01-15T19:00:00Z",
    "end": "2027-01-15T22:30:00Z",
    "blocked_start": "2027-01-15T18:15:00Z",
    "blocked_end": "2027-01-15T22:30:00Z",
    "reason": "Public night",
    "contact": "Somebody",
    "cameras_unplugged": True,
}


def make_archive(mocker: Any, response: Any, **kwargs: Any) -> tuple[PortalTaskArchive, AsyncMock]:
    archive = PortalTaskArchive(
        url="http://localhost:8000", token="t", auto_update=False, on_tasks_changed=AsyncMock(), **kwargs
    )
    archive._aiohttp_session = MagicMock()
    request = AsyncMock(side_effect=response)
    mocker.patch("pyobs.robotic.storage.portal.taskarchive.http_request_paginated", request)
    return archive, request


@pytest.mark.asyncio
async def test_off_by_default(mocker: Any) -> None:
    archive, request = make_archive(mocker, [[]] * 5)
    mocker.patch.object(archive, "last_update_time", AsyncMock(return_value=Time("2027-01-01T00:00:00")))
    mocker.patch.object(archive, "_poll_instrument_capabilities", AsyncMock())
    await archive._poll()
    assert archive.has_reservations is False
    assert archive.get_reservations() == []
    assert not any("reservations" in c.args[1] for c in request.await_args_list)


@pytest.mark.asyncio
async def test_unknown_until_loaded_and_kept_on_errors(mocker: Any) -> None:
    archive, _ = make_archive(mocker, [InvalidResponseError(404), [DATA], InvalidResponseError(503)], reservations=True)
    assert archive.has_reservations is True
    await archive._poll_reservations()
    assert archive.get_reservations() is None

    await archive._poll_reservations()
    reservations = archive.get_reservations()
    assert reservations is not None and len(reservations) == 1
    assert reservations[0].blocked_start == Time("2027-01-15T18:15:00", scale="utc")
    assert reservations[0].cameras_unplugged is True

    await archive._poll_reservations()
    assert archive.get_reservations() == reservations


@pytest.mark.asyncio
async def test_changes_are_announced_once_tasks_are_known(mocker: Any) -> None:
    archive, _ = make_archive(mocker, [[DATA], [DATA], [DATA], []], reservations=True)
    changed: Any = archive._on_tasks_changed
    await archive._poll_reservations()
    changed.assert_not_awaited()

    archive._last_update = Time.now()
    await archive._poll_reservations()
    await archive._poll_reservations()
    assert changed.await_count == 1

    # deleted
    await archive._poll_reservations()
    assert changed.await_count == 2
    assert archive.get_reservations() == []


@pytest.mark.asyncio
async def test_failed_announcement_is_repeated(mocker: Any) -> None:
    archive, _ = make_archive(mocker, [[DATA], [DATA]], reservations=True)
    changed: Any = archive._on_tasks_changed
    changed.side_effect = [RuntimeError, None]
    archive._last_update = Time.now()
    await archive._poll_reservations()
    await archive._poll_reservations()
    assert changed.await_count == 2
