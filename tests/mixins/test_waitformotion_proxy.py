"""Tests for the module check in WaitForMotionMixin."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import pytest

from pyobs.mixins import WaitForMotionMixin
from pyobs.modules import Module


class Waiter(Module, WaitForMotionMixin):
    def __init__(self) -> None:
        Module.__init__(self)
        WaitForMotionMixin.__init__(self, wait_for_modules=["dome"])


@pytest.mark.asyncio
async def test_rejects_module_without_imotion() -> None:
    waiter = Waiter()
    waiter.has_proxy = AsyncMock(return_value=False)  # type: ignore[method-assign]

    with pytest.raises(ValueError, match="derived from IMotion"):
        await waiter._wait_for_motion(asyncio.Event())
