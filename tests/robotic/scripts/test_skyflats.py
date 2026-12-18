from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from pyobs.interfaces import FlatFieldCapabilities, IFlatField
from pyobs.robotic.scripts.calibration import skyflats
from pyobs.robotic.scripts.calibration.skyflats import SkyFlatsScript
from pyobs.robotic.utils.skyflats.priorities.const import ConstSkyflatPriorities
from tests.helpers import make_proxy_cm

MODULE_FUNCTIONS: dict[str, str | dict[str, str]] = {
    "1x1": {"clear": "exp(-1.2*(h+4.7))"},
    "2x2": {"clear": "exp(-1.2*(h+5.1))"},
}
SCRIPT_FUNCTIONS = "exp(-0.9*(h+3.9))"
CAPS = FlatFieldCapabilities(functions=MODULE_FUNCTIONS, min_exptime=0.7, max_exptime=8.0)


def make_script(caps: FlatFieldCapabilities | None = CAPS, **kwargs: Any) -> tuple[SkyFlatsScript, AsyncMock]:
    script = SkyFlatsScript.model_validate(
        {
            "roof": "roof",
            "telescope": "telescope",
            "flatfield": "flatfield",
            "priorities": ConstSkyflatPriorities(priorities={}),
            **kwargs,
        },
        context={"comm": MagicMock()},
    )
    proxy = MagicMock()
    proxy.wait_for_capabilities = AsyncMock(return_value=caps)
    script.comm.proxy = MagicMock(return_value=make_proxy_cm(proxy))
    return script, proxy.wait_for_capabilities


@pytest.mark.asyncio
async def test_module_values_are_used_if_the_script_sets_nothing() -> None:
    script, wait = make_script()

    assert await script._exposure_settings() == (MODULE_FUNCTIONS, 0.7, 8.0)
    wait.assert_awaited_once_with(IFlatField)


@pytest.mark.asyncio
async def test_script_values_win_if_set_and_the_module_is_not_asked() -> None:
    script, wait = make_script(functions=SCRIPT_FUNCTIONS, min_exptime=1.0, max_exptime=3.0)

    assert await script._exposure_settings() == (SCRIPT_FUNCTIONS, 1.0, 3.0)
    wait.assert_not_awaited()


@pytest.mark.asyncio
async def test_only_what_the_script_leaves_empty_comes_from_the_module() -> None:
    script, _ = make_script(functions=SCRIPT_FUNCTIONS, max_exptime=3.0)

    assert await script._exposure_settings() == (SCRIPT_FUNCTIONS, 0.7, 3.0)


@pytest.mark.asyncio
async def test_empty_functions_of_an_old_config_count_as_unset() -> None:
    script, _ = make_script(functions={})

    functions, _, _ = await script._exposure_settings()

    assert functions == MODULE_FUNCTIONS


@pytest.mark.asyncio
async def test_script_falls_back_to_its_own_values_and_the_old_defaults_if_nothing_is_advertised() -> None:
    script, _ = make_script(caps=None, functions=SCRIPT_FUNCTIONS)

    assert await script._exposure_settings() == (SCRIPT_FUNCTIONS, 0.5, 5.0)


@pytest.mark.asyncio
async def test_no_functions_anywhere_is_an_error() -> None:
    script, _ = make_script(caps=None)

    with pytest.raises(ValueError, match="flatfield"):
        await script._exposure_settings()


@pytest.mark.asyncio
async def test_run_gives_the_scheduler_the_resolved_values(monkeypatch: pytest.MonkeyPatch) -> None:
    script, _ = make_script()
    script._observer = MagicMock()
    created = MagicMock(return_value=AsyncMock())
    monkeypatch.setattr(skyflats, "Scheduler", created)

    await script.run(None)

    args, kwargs = created.call_args
    assert args[0] == MODULE_FUNCTIONS
    assert kwargs["min_exptime"] == 0.7
    assert kwargs["max_exptime"] == 8.0
