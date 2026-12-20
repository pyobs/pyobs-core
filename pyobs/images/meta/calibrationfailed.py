class CalibrationFailed:
    """Set by the Calibration processor on an image that it passed on uncalibrated."""

    def __init__(self, reason: str):
        self.reason = reason


__all__ = ["CalibrationFailed"]
