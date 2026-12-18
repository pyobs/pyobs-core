from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from astropy.coordinates import SkyCoord

from pyobs.comm import Comm
from pyobs.interfaces import IAcquisition, IPointingRaDec, IPointingSeries
from pyobs.modules.robotic import PointingSeries
from pyobs.utils import exceptions as exc
from tests.helpers import make_proxy_cm


def make_series() -> tuple[PointingSeries, MagicMock, MagicMock, MagicMock]:
    series = PointingSeries(grid=[], acquisition="acquisition", telescope="telescope", comm=MagicMock(spec=Comm))
    telescope = MagicMock(spec=[*dir(IPointingRaDec), *dir(IPointingSeries)])
    telescope.move_radec = AsyncMock()
    telescope.add_pointing_measurement = AsyncMock()
    acquisition = MagicMock(spec=IAcquisition)
    acquisition.acquire_target = AsyncMock()

    def proxy_se(name: object, iface: object = None) -> MagicMock:
        return make_proxy_cm(acquisition if name == "acquisition" else telescope)

    series._comm.proxy = MagicMock(side_effect=proxy_se)
    series._comm.safe_proxy = MagicMock(side_effect=proxy_se)
    return series, telescope, acquisition, series._comm


@pytest.mark.asyncio
async def test_process_point_acquires_once_without_adding_a_measurement() -> None:
    series, telescope, acquisition, _ = make_series()

    assert await series._process_point(SkyCoord(10.0, 20.0, unit="deg")) is True

    telescope.move_radec.assert_awaited_once_with(10.0, 20.0)
    acquisition.acquire_target.assert_awaited_once()
    # Acquisition adds the pointing measurement itself when it converges
    telescope.add_pointing_measurement.assert_not_awaited()


@pytest.mark.asyncio
async def test_process_point_returns_false_when_acquisition_fails() -> None:
    series, telescope, acquisition, _ = make_series()
    acquisition.acquire_target.side_effect = exc.AcquisitionError("failed")

    assert await series._process_point(SkyCoord(10.0, 20.0, unit="deg")) is False

    telescope.add_pointing_measurement.assert_not_awaited()
