"""The state of an interface (a dataclass, see pyobs.interfaces) as plain JSON values, e.g. for the control socket
(specs/plans/2026-12-09-module-state-via-control-socket.md)."""

from __future__ import annotations

from typing import Any

import astropy.time
from pydantic import TypeAdapter

_ADAPTER: TypeAdapter[Any] = TypeAdapter(object)


def _fallback(value: Any) -> Any:
    """For what pydantic doesn't know: times as ISO strings (UTC), numpy scalars as Python numbers, the rest as
    strings."""
    if isinstance(value, astropy.time.Time):
        return str(value.utc.isot) if value.isscalar else [str(t) for t in value.utc.isot]
    item = getattr(value, "item", None)
    if callable(item):  # numpy scalar
        try:
            return to_json(item())
        except (TypeError, ValueError):
            pass
    return str(value)


def to_json(value: Any) -> Any:
    """Converts a state, or a part of one, to what json.dumps takes: dataclasses to dicts, enums to their value, times
    to ISO strings (UTC), numpy scalars to Python numbers. NaN and infinity become None, since JSON has no such numbers.
    Anything else becomes its string."""
    return _ADAPTER.dump_python(value, mode="json", fallback=_fallback)


__all__ = ["to_json"]
