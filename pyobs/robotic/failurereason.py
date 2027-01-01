"""Short reasons for a failed observation, for the observer.

They are fixed texts, since the message of an exception can have internal details like addresses, and everyone who may
see the observation sees the reason. The full error is in the log.
"""

from pyobs.utils import exceptions as exc

BAD_WEATHER = "Bad weather"
LOCAL_MODE = "Telescope or another device was set to local mode"
TOO_LONG = "Took longer than planned"
STOPPED = "Robotic system was stopped"
INTERNAL_ERROR = "Internal error"

# The first match counts, so a class comes before its base classes.
_REASONS: list[tuple[type[exc.PyobsError], str]] = [
    (exc.ModuleLocalError, LOCAL_MODE),
    (exc.AcquisitionError, "Target could not be acquired"),
    (exc.FocusError, "Focusing failed"),
    (exc.GrabImageError, "Camera error"),
    (exc.PointingLimitError, "Target is outside the limits of the telescope"),
    (exc.MotionError, "Telescope or another device could not be moved"),
    (exc.AbortedError, "Was aborted"),
    (exc.ForbiddenError, INTERNAL_ERROR),
    (exc.RemoteError, "A module did not respond"),
]


def failure_reason(error: BaseException) -> str:
    """The reason to show for an error that ended a task, `INTERNAL_ERROR` for everything unexpected."""
    return next((reason for cls, reason in _REASONS if isinstance(error, cls)), INTERNAL_ERROR)


__all__ = ["BAD_WEATHER", "INTERNAL_ERROR", "LOCAL_MODE", "STOPPED", "TOO_LONG", "failure_reason"]
