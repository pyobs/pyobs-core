"""Tests for temporary log levels and the check for signal handlers."""

from __future__ import annotations

import logging
import os
import signal
import time
from collections.abc import Iterator

import pytest

from pyobs.utils.diagnostics import TemporaryLogLevels, catches_signal
from pyobs.utils.logging.context import ModuleNameFilter, module_name

NAME = "pyobs_test_diagnostics"


@pytest.fixture
def logger() -> Iterator[logging.Logger]:
    logger = logging.getLogger(NAME)
    logger.setLevel(logging.WARNING)
    yield logger
    logger.setLevel(logging.NOTSET)


def wait_for_level(logger: logging.Logger, level: int) -> None:
    deadline = time.monotonic() + 5
    while logger.level != level and time.monotonic() < deadline:
        time.sleep(0.01)
    assert logger.level == level


def test_goes_back(logger: logging.Logger, caplog) -> None:
    caplog.set_level(logging.INFO)
    caplog.handler.addFilter(ModuleNameFilter())
    module_name.set("camera")
    TemporaryLogLevels().set("debug", NAME, minutes=0.2 / 60)
    assert logger.level == logging.DEBUG
    wait_for_level(logger, logging.WARNING)
    time.sleep(0.1)
    assert [r.pyobs_module for r in caplog.records if "back to normal" in r.message] == ["camera"]


def test_second_change_replaces_first(logger: logging.Logger) -> None:
    """The first timer must not end the second change, and the level goes back to the one before both."""
    levels = TemporaryLogLevels()
    levels.set("debug", NAME, minutes=0.2 / 60)
    levels.set("info", NAME, minutes=1 / 60)
    time.sleep(0.5)
    assert logger.level == logging.INFO
    wait_for_level(logger, logging.WARNING)


@pytest.mark.parametrize(
    "level,name,minutes", [("loud", NAME, 1), ("debug", "pyobs_typo", 1), ("debug", NAME, 0), ("debug", NAME, 1e300)]
)
def test_invalid(logger: logging.Logger, level: str, name: str, minutes: float) -> None:
    with pytest.raises(ValueError):
        TemporaryLogLevels().set(level, name, minutes)
    assert logger.level == logging.WARNING


def test_catches_signal() -> None:
    old = signal.signal(signal.SIGUSR2, lambda *_: None)
    try:
        assert catches_signal(os.getpid(), signal.SIGUSR2)
        signal.signal(signal.SIGUSR2, signal.SIG_DFL)
        assert not catches_signal(os.getpid(), signal.SIGUSR2)
    finally:
        signal.signal(signal.SIGUSR2, old)
