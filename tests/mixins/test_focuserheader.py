from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest

from pyobs.interfaces import FitsHeaderEntry
from pyobs.interfaces.IFocuser import FocuserState
from pyobs.mixins import FocuserHeaderMixin


class Base:
    def __init__(self, **kwargs: Any) -> None:
        self.extra = kwargs


class Focuser(FocuserHeaderMixin, Base):
    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._comm = MagicMock()
        self._comm.get_own_state.return_value = FocuserState(focus=12.5, focus_offset=0.25)

    @property
    def comm(self) -> Any:
        return self._comm


@pytest.mark.asyncio
async def test_default_names() -> None:
    hdr = await Focuser().get_fits_header_before()
    assert hdr["FOCUS"] == FitsHeaderEntry(12.5, "Focus value [mm]")
    assert hdr["FOCOFF"] == FitsHeaderEntry(0.25, "Focus offset [mm]")


@pytest.mark.asyncio
async def test_custom_names_replace_defaults() -> None:
    hdr = await Focuser(focus_header="CAMFOC", focus_offset_header="CAMFOCOF").get_fits_header_before()
    assert hdr["CAMFOC"].value == 12.5
    assert hdr["CAMFOCOF"].value == 0.25
    assert "FOCUS" not in hdr and "FOCOFF" not in hdr


def test_names_are_not_passed_on_to_the_next_class() -> None:
    focuser = Focuser(focus_header="CAMFOC", other=1)
    assert focuser.extra == {"other": 1}


@pytest.mark.asyncio
async def test_defaults_work_when_init_is_skipped() -> None:
    class SkipsInit(FocuserHeaderMixin):
        def __init__(self) -> None:
            self._comm = MagicMock()
            self._comm.get_own_state.return_value = FocuserState(focus=1.0, focus_offset=0.0)

        @property
        def comm(self) -> Any:
            return self._comm

    hdr = await SkipsInit().get_fits_header_before()
    assert hdr["FOCUS"].value == 1.0
