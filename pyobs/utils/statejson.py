"""The state of an interface (a dataclass, see pyobs.interfaces) as plain JSON values, e.g. for the control socket
(specs/plans/2026-12-09-module-state-via-control-socket.md)."""

from __future__ import annotations

import dataclasses
import enum
import math
from typing import Any

import astropy.time


def to_json(value: Any) -> Any:
    """Converts a state, or a part of one, to what json.dumps takes: dataclasses to dicts, enums to their value, times
    to ISO strings (UTC), numpy scalars to Python numbers. NaN and infinity become None, since JSON has no such numbers.
    Anything else becomes its string."""
    if isinstance(value, enum.Enum):
        return to_json(value.value)
    if value is None:
        return None
    # exact Python types, also for subclasses (np.float64 is a float)
    if isinstance(value, bool):
        return bool(value)
    if isinstance(value, int):
        return int(value)
    if isinstance(value, str):
        return str(value)
    if isinstance(value, float):
        return float(value) if math.isfinite(value) else None
    if isinstance(value, astropy.time.Time):
        return str(value.utc.isot) if value.isscalar else [str(t) for t in value.utc.isot]
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: to_json(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, dict):
        return {str(k): to_json(v) for k, v in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        return [to_json(v) for v in value]
    item = getattr(value, "item", None)
    if callable(item):  # numpy scalar
        try:
            return to_json(item())
        except (TypeError, ValueError):
            pass
    return str(value)


__all__ = ["to_json"]
