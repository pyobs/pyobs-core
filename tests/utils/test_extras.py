"""A clear error message when a package from the full extra is missing (#1111)."""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from pyobs import application
from pyobs.application import Application
from pyobs.cli.pyobs import PyobsCLI
from pyobs.utils import extras
from pyobs.utils.extras import (
    _IMPORT_ALIASES,
    exit_if_missing_extra,
    full_extra_requirements,
    import_or_exit,
    missing_extra_message,
    missing_extra_package,
)

REQUIRES = [
    "numpy>=2.2.5,<3",
    'psutil>=7.2.2; extra == "full"',
    'python-daemon>=3.1.2,<4; extra == "full"',
    'logging-journald>=0.6.11; extra == "full"',
    'influxdb-client>=1.49.0; extra == "full"',
    'influxdb-client>=1.49.0; extra == "influx"',
    'sep>=1.4.1,<2; sys_platform == "linux" and extra == "full"',
    'pandas>=2.2.3; extra == "full"',
    'opencv-python-headless>=4.10.0.84; extra == "full"',
    'matrix-nio>=0.25.2; extra == "full"',
    'python-telegram-bot~=22.0; extra == "full"',
    'qtpy>=2.4.3; extra == "gui"',
]


def missing(name: str | None) -> ModuleNotFoundError:
    return ModuleNotFoundError(f"No module named {name!r}", name=name)


@pytest.fixture
def fake_requires():
    with patch.object(extras, "requires", return_value=REQUIRES):
        yield


def test_requirements_are_only_the_full_extra(fake_requires) -> None:
    reqs = full_extra_requirements()
    assert "psutil" in reqs
    assert "sep" in reqs  # marker combined with a platform condition
    assert "numpy" not in reqs  # base dependency
    assert "qtpy" not in reqs  # other extra


@pytest.mark.parametrize(
    "import_name, package",
    [
        ("psutil", "psutil"),
        ("pandas", "pandas"),
        ("pandas.core.frame", "pandas"),  # submodule: the top-level package counts
        ("daemon", "python-daemon"),
        ("logging_journald", "logging-journald"),
        ("influxdb_client", "influxdb-client"),
        ("cv2", "opencv-python-headless"),
        ("nio", "matrix-nio"),
        ("telegram", "python-telegram-bot"),
    ],
)
def test_missing_extra_package(fake_requires, import_name: str, package: str) -> None:
    assert missing_extra_package(missing(import_name)) == package


@pytest.mark.parametrize("import_name", ["numpy", "qtpy", "some_plugin_lib", None])
def test_other_errors_are_left_alone(fake_requires, import_name: str | None) -> None:
    assert missing_extra_package(missing(import_name)) is None
    assert missing_extra_message(missing(import_name), "pyobsd") is None


def test_import_error_that_is_not_a_missing_module_is_left_alone(fake_requires) -> None:
    assert missing_extra_package(ImportError("cannot import name 'x' from 'psutil'", name="psutil")) is None


def test_message(fake_requires) -> None:
    assert (
        missing_extra_message(missing("pandas"), "pyobs.modules.telescope.DummyRaDecTelescope")
        == "pyobs.modules.telescope.DummyRaDecTelescope needs pyobs-core[full] (missing: pandas): "
        "pip install 'pyobs-core[full]'"
    )


def test_exit_if_missing_extra(fake_requires) -> None:
    with pytest.raises(SystemExit, match=r"pyobsd needs pyobs-core\[full\] \(missing: psutil\)"):
        exit_if_missing_extra(missing("psutil"), "pyobsd")
    exit_if_missing_extra(missing("some_plugin_lib"), "pyobsd")  # returns


def test_no_metadata_means_no_hint() -> None:
    from importlib.metadata import PackageNotFoundError

    with patch.object(extras, "requires", side_effect=PackageNotFoundError):
        assert missing_extra_package(missing("psutil")) is None


def test_every_requirement_of_the_real_extra_is_matched() -> None:
    """A package added to the extra whose import name differs from its name needs an alias."""
    reqs = full_extra_requirements()
    assert "psutil" in reqs, "metadata of pyobs-core not found, is it installed?"
    aliased = {dist: alias for alias, dist in _IMPORT_ALIASES.items()}
    for req in reqs:
        import_name = aliased.get(req, req.removeprefix("python-").replace("-", "_"))
        assert missing_extra_package(missing(import_name)) == req, f"no import name matches {req}"


def test_import_or_exit(monkeypatch) -> None:
    monkeypatch.setitem(sys.modules, "psutil", None)  # import raises ModuleNotFoundError
    with pytest.raises(SystemExit, match=r"--x needs pyobs-core\[full\]"):
        import_or_exit("psutil", "--x")


def test_import_or_exit_reraises_other_errors() -> None:
    with pytest.raises(ModuleNotFoundError):
        import_or_exit("some_plugin_lib_that_does_not_exist", "--x")


@pytest.mark.parametrize("option, config", [("daemon", {"pid_file": "p.pid"}), ("logging_journald", {"syslog": True})])
def test_pyobs_cli_checks_options_before_daemonizing(monkeypatch, option: str, config: dict) -> None:
    monkeypatch.setitem(sys.modules, option, None)
    cli = PyobsCLI()
    cli._config = {"pid_file": None, "syslog": False, **config}
    with pytest.raises(SystemExit, match=r"needs pyobs-core\[full\] \(missing: "):
        cli.run()


@pytest.mark.asyncio
async def test_application_logs_hint_for_module_class(mocker, caplog, tmp_path: Path) -> None:
    mocker.patch.object(application.logging, "basicConfig")
    config = tmp_path / "test_module.yaml"
    config.write_text("class: pyobs.modules.telescope.DummyRaDecTelescope\n")

    with patch.object(application, "get_class_from_string", side_effect=missing("pandas")):
        with caplog.at_level(logging.ERROR, logger="pyobs.application"):
            with pytest.raises(ModuleNotFoundError):
                Application(config=str(config))

    assert "pyobs.modules.telescope.DummyRaDecTelescope needs pyobs-core[full] (missing: pandas)" in caplog.text
