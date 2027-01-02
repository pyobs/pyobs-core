from __future__ import annotations

import logging
from dataclasses import dataclass, field

# A power warning is over when the power is this much below the limit, so that it does not come and go at the limit.
POWER_HYSTERESIS = 5.0


@dataclass(frozen=True)
class CoolingReading:
    """One reading of a cooled camera. ``None`` for what the camera does not report.

    Attributes:
        enabled: Whether cooling is on.
        setpoint: Setpoint in degC.
        power: Cooler power in percent.
        temperature: Sensor temperature in degC.
        extra: More values to log, e.g. the temperature of the base plate.
    """

    enabled: bool
    setpoint: float | None = None
    power: float | None = None
    temperature: float | None = None
    extra: dict[str, float | bool] = field(default_factory=dict)


@dataclass(frozen=True)
class CoolingAlert:
    """Something to tell the user.

    Attributes:
        level: Log level.
        message: Text of the message.
    """

    level: int
    message: str


class _Problem:
    """Whether there is a problem, which only changes after all readings have said so for a while."""

    def __init__(self, delay: float) -> None:
        self._delay = delay
        self._since: float | None = None
        self.active = False

    def update(self, bad: bool, good: bool, now: float) -> bool:
        """Adds a reading, which may be neither bad nor good.

        Returns:
            Whether ``active`` has changed.
        """
        if not (good if self.active else bad):
            self._since = None
            return False
        if self._since is None:
            self._since = now
        if now - self._since < self._delay:
            return False
        self._since = None
        self.active = not self.active
        return True

    def restart(self) -> None:
        """Starts the time again."""
        self._since = None

    def clear(self) -> None:
        """Forgets everything."""
        self._since = None
        self.active = False


class CoolingMonitor:
    """Decides when a cooled camera needs attention: the cooler runs at its limit, or the sensor is off its setpoint.

    No I/O and no timing, callers pass the readings and the time. Each problem is reported once, and once more when it
    is over. Use one instance per camera.
    """

    def __init__(
        self, max_power: float | None = 95.0, max_deviation: float | None = 1.0, alert_after: float = 600.0
    ) -> None:
        """Creates a new monitor.

        Args:
            max_power: Cooler power in percent from which on to warn, None for no check.
            max_deviation: Maximum difference between sensor temperature and setpoint in degC, None for no check.
            alert_after: Time in seconds that a problem has to last before it is reported, and has to be gone before
                it is over.
        """
        if max_deviation is not None and max_deviation <= 0:
            raise ValueError("max_deviation must be positive.")
        if alert_after < 0:
            raise ValueError("alert_after must not be negative.")

        self._max_power = max_power
        self._max_deviation = max_deviation
        self._minutes = alert_after / 60.0
        self._power = _Problem(alert_after)
        self._deviation = _Problem(alert_after)

    @property
    def enabled(self) -> bool:
        """Whether there is anything to check."""
        return self._max_power is not None or self._max_deviation is not None

    def update(self, reading: CoolingReading, ramping: bool, now: float) -> list[CoolingAlert]:
        """Adds a reading.

        Args:
            reading: Reading from the camera.
            ramping: Whether the setpoint is being changed. Nothing is checked then, and the time starts again.
            now: Time of the reading in seconds, from any clock that does not jump.

        Returns:
            What to report now.
        """
        if not reading.enabled:
            self._power.clear()
            self._deviation.clear()
            return []
        if ramping:
            self._power.restart()
            self._deviation.restart()
            return []

        alerts = []
        if alert := self._check_power(reading, now):
            alerts.append(alert)
        if alert := self._check_deviation(reading, now):
            alerts.append(alert)
        return alerts

    def _check_power(self, reading: CoolingReading, now: float) -> CoolingAlert | None:
        if self._max_power is None or reading.power is None:
            return None
        bad, good = reading.power >= self._max_power, reading.power < self._max_power - POWER_HYSTERESIS
        if not self._power.update(bad, good, now):
            return None
        if self._power.active:
            return CoolingAlert(
                logging.WARNING,
                f"Cooler has been at its limit for {self._minutes:.0f} min, now at {reading.power:.0f}% power. "
                "It may not be able to hold the setpoint.",
            )
        return CoolingAlert(logging.INFO, f"Cooler is no longer at its limit, now at {reading.power:.0f}% power.")

    def _check_deviation(self, reading: CoolingReading, now: float) -> CoolingAlert | None:
        if self._max_deviation is None or reading.temperature is None or reading.setpoint is None:
            return None
        bad = abs(reading.temperature - reading.setpoint) > self._max_deviation
        if not self._deviation.update(bad, not bad, now):
            return None
        if self._deviation.active:
            power = "" if reading.power is None else f", cooler at {reading.power:.0f}% power"
            return CoolingAlert(
                logging.ERROR,
                f"Sensor has been off its setpoint for {self._minutes:.0f} min: {reading.temperature:.1f}°C instead of "
                f"{reading.setpoint:.1f}°C{power}.",
            )
        return CoolingAlert(logging.INFO, f"Sensor is back at its setpoint of {reading.setpoint:.1f}°C.")


__all__ = ["CoolingAlert", "CoolingMonitor", "CoolingReading"]
