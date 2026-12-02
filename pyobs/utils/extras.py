"""Helpers for a clear error message when a package from the ``full`` extra is missing (#1111).

A plain ``pip install pyobs-core`` only installs the packages that pyobs-gui needs. Hosts that run
modules install ``pyobs-core[full]``. Without it, a module fails with a bare
``ModuleNotFoundError`` that doesn't say what to do. These helpers recognize such an error by
comparing the missing import name with the requirements of the ``full`` extra, which are read from
pyobs-core's own metadata, so a new package in the extra is covered without changes here.

The missing package is not installed, so its distribution can't be looked up via
:func:`importlib.metadata.packages_distributions`. The import name is therefore compared with the
requirement name instead (``influxdb_client`` for ``influxdb-client``, ``daemon`` for
``python-daemon``). The few packages whose import name is unrelated to the distribution name are
listed in ``_IMPORT_ALIASES``; a test checks that every requirement of the extra can be matched.
"""

from __future__ import annotations

import importlib
import re
import sys
from importlib.metadata import PackageNotFoundError, requires

# import names that cannot be derived from the distribution name -> distribution name
_IMPORT_ALIASES: dict[str, str] = {
    "cv2": "opencv-python-headless",
    "nio": "matrix-nio",
    "telegram": "python-telegram-bot",
}

_EXTRA = "full"


def _normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def full_extra_requirements() -> list[str]:
    """Normalized distribution names of the requirements in pyobs-core's ``full`` extra."""
    try:
        reqs = requires("pyobs-core")
    except PackageNotFoundError:
        return []

    names: list[str] = []
    for req in reqs or []:
        if not re.search(rf"""extra\s*==\s*['"]{_EXTRA}['"]""", req):
            continue
        match = re.match(r"[A-Za-z0-9._-]+", req)
        if match is not None:
            names.append(_normalize(match.group(0)))
    return names


def missing_extra_package(exc: ImportError) -> str | None:
    """Name of the ``full`` extra requirement that the failed import belongs to, or None.

    Args:
        exc: The import error. Only a missing module (``name`` set) can match.

    Returns:
        The distribution name, e.g. ``python-daemon`` for a missing ``daemon``, or None if the
        missing module is not part of the ``full`` extra (e.g. a plugin's own dependency).
    """
    if not isinstance(exc, ModuleNotFoundError) or not exc.name:
        return None

    top = _normalize(exc.name.split(".")[0])
    top = _normalize(_IMPORT_ALIASES.get(top, top))
    for req in full_extra_requirements():
        if top in (req, req.removeprefix("python-")):
            return req
    return None


def missing_extra_message(exc: ImportError, what: str) -> str | None:
    """Hint for a missing package of the ``full`` extra, or None if the error is something else.

    Args:
        exc: The import error.
        what: What needed the package, e.g. ``pyobsd`` or a module class.
    """
    package = missing_extra_package(exc)
    if package is None:
        return None
    return f"{what} needs pyobs-core[full] (missing: {package}): pip install 'pyobs-core[full]'"


def exit_if_missing_extra(exc: ImportError, what: str) -> None:
    """Exit with the hint if ``exc`` is a missing ``full`` extra package, otherwise return."""
    message = missing_extra_message(exc, what)
    if message is not None:
        sys.exit(message)


def import_or_exit(name: str, what: str) -> None:
    """Import ``name``, exiting with the hint if it is missing from the ``full`` extra.

    Used to fail early and visibly, e.g. before a process daemonizes and loses stderr.
    """
    try:
        importlib.import_module(name)
    except ModuleNotFoundError as e:
        exit_if_missing_extra(e, what)
        raise


__all__ = [
    "exit_if_missing_extra",
    "full_extra_requirements",
    "import_or_exit",
    "missing_extra_message",
    "missing_extra_package",
]
