"""Tests for ModuleState.LOCAL: somebody on site controls the device, so the module accepts no commands."""

from __future__ import annotations

from typing import Any

import pytest

from pyobs.interfaces import FitsHeaderEntry, IAbortable, IFitsHeaderBefore
from pyobs.modules import Module
from pyobs.utils import exceptions as exc
from pyobs.utils.enums import ModuleState


class _Device(Module, IAbortable, IFitsHeaderBefore):
    def __init__(self, **kwargs: Any):
        Module.__init__(self, **kwargs)
        self.aborted = False

    async def abort(self, **kwargs: Any) -> None:
        self.aborted = True

    async def get_fits_header_before(
        self, namespaces: list[str] | None = None, **kwargs: Any
    ) -> dict[str, FitsHeaderEntry]:
        return {"TEST": FitsHeaderEntry(1, "")}


@pytest.mark.asyncio
async def test_commands_are_rejected_in_local_mode() -> None:
    module = _Device()
    await module.set_state(ModuleState.LOCAL)
    with pytest.raises(exc.ModuleLocalError):
        await module.execute("abort", sender="tester")
    assert module.aborted is False

    await module.set_state(ModuleState.READY)
    await module.execute("abort", sender="tester")
    assert module.aborted is True


@pytest.mark.asyncio
async def test_headers_and_module_methods_work_in_local_mode() -> None:
    module = _Device()
    await module.set_state(ModuleState.LOCAL)
    assert "TEST" in await module.execute("get_fits_header_before", sender="tester")
    await module.execute("get_permitted_methods", sender="tester")


@pytest.mark.asyncio
async def test_reset_error_does_not_end_local_mode() -> None:
    module = _Device()
    await module.set_state(ModuleState.LOCAL)
    await module.execute("reset_error", sender="tester")
    assert module._state == ModuleState.LOCAL


def test_local_error_does_not_count_as_remote_error() -> None:
    error = exc.ModuleLocalError("local")
    error.remote_module = "telescope"  # type: ignore[attr-defined]
    assert Module._counts_as_remote_error(error) is False
