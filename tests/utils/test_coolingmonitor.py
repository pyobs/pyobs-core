"""Tests for CoolingMonitor. Time is passed in, one reading per minute."""

from __future__ import annotations

import logging

import pytest

from pyobs.utils.coolingmonitor import CoolingAlert, CoolingMonitor, CoolingReading

OK = CoolingReading(enabled=True, setpoint=-10.0, power=70.0, temperature=-10.0)
FULL = CoolingReading(enabled=True, setpoint=-10.0, power=100.0, temperature=-10.0)
WARM = CoolingReading(enabled=True, setpoint=-10.0, power=70.0, temperature=-8.0)


class Clock:
    """Feeds readings into a monitor, one per minute."""

    def __init__(self, monitor: CoolingMonitor) -> None:
        self.monitor = monitor
        self.now = 1000.0

    def feed(self, reading: CoolingReading, count: int, ramping: bool = False) -> list[tuple[int, CoolingAlert]]:
        """Returns the alerts together with the number of the reading."""
        alerts = []
        for i in range(count):
            alerts += [(i, a) for a in self.monitor.update(reading, ramping, self.now)]
            self.now += 60.0
        return alerts


def test_nothing_to_report() -> None:
    assert Clock(CoolingMonitor()).feed(OK, 100) == []


def test_power_warns_once_after_delay() -> None:
    alerts = Clock(CoolingMonitor()).feed(FULL, 100)
    assert [(i, a.level) for i, a in alerts] == [(10, logging.WARNING)]
    assert "100% power" in alerts[0][1].message
    assert "10 min" in alerts[0][1].message


@pytest.mark.parametrize("temperature", [-8.0, -12.0])
def test_deviation_is_an_error_in_both_directions(temperature: float) -> None:
    reading = CoolingReading(enabled=True, setpoint=-10.0, power=100.0, temperature=temperature)
    alerts = Clock(CoolingMonitor(max_power=None)).feed(reading, 100)
    assert [(i, a.level) for i, a in alerts] == [(10, logging.ERROR)]
    assert f"{temperature:.1f}°C instead of -10.0°C, cooler at 100% power" in alerts[0][1].message


def test_limits() -> None:
    at_limit = CoolingReading(enabled=True, setpoint=-10.0, power=95.0, temperature=-9.0)
    alerts = Clock(CoolingMonitor()).feed(at_limit, 20)
    assert [a.level for _, a in alerts] == [logging.WARNING]  # 95% is too much, 1.0 degC is not
    below = CoolingReading(enabled=True, setpoint=-10.0, power=94.0, temperature=-9.0)
    assert Clock(CoolingMonitor()).feed(below, 20) == []


def test_single_good_reading_starts_again() -> None:
    clock = Clock(CoolingMonitor())
    assert clock.feed(FULL, 9) == []
    assert clock.feed(OK, 1) == []
    assert clock.feed(FULL, 10) == []
    assert len(clock.feed(FULL, 1)) == 1


def test_power_is_over_only_below_hysteresis() -> None:
    clock = Clock(CoolingMonitor())
    clock.feed(FULL, 11)
    between = CoolingReading(enabled=True, setpoint=-10.0, power=92.0, temperature=-10.0)
    assert clock.feed(between, 30) == []
    alerts = clock.feed(OK, 30)
    assert [(i, a.level) for i, a in alerts] == [(10, logging.INFO)]
    # and it can warn again
    assert [a.level for _, a in clock.feed(FULL, 30)] == [logging.WARNING]


def test_deviation_over() -> None:
    clock = Clock(CoolingMonitor())
    clock.feed(WARM, 11)
    assert [(i, a.level) for i, a in clock.feed(OK, 30)] == [(10, logging.INFO)]


def test_ramp_is_ignored_and_starts_time_again() -> None:
    clock = Clock(CoolingMonitor())
    assert clock.feed(WARM, 9) == []
    assert clock.feed(WARM, 60, ramping=True) == []
    assert [i for i, _ in clock.feed(WARM, 20)] == [10]


def test_ramp_does_not_repeat_known_problem() -> None:
    clock = Clock(CoolingMonitor())
    assert len(clock.feed(WARM, 11)) == 1
    clock.feed(WARM, 5, ramping=True)
    assert clock.feed(WARM, 30) == []


def test_switching_off_forgets_problem() -> None:
    clock = Clock(CoolingMonitor())
    assert len(clock.feed(WARM, 11)) == 1
    off = CoolingReading(enabled=False, setpoint=20.0, power=100.0, temperature=15.0)
    assert clock.feed(off, 60) == []
    assert clock.feed(OK, 60) == []
    assert [i for i, _ in clock.feed(WARM, 20)] == [10]


def test_missing_values() -> None:
    monitor = CoolingMonitor()
    assert Clock(monitor).feed(CoolingReading(enabled=True), 100) == []
    no_setpoint = CoolingReading(enabled=True, power=100.0, temperature=5.0)
    assert [a.level for _, a in Clock(monitor).feed(no_setpoint, 100)] == [logging.WARNING]
    no_power = CoolingReading(enabled=True, setpoint=-10.0, temperature=5.0)
    alerts = Clock(CoolingMonitor()).feed(no_power, 100)
    assert [a.level for _, a in alerts] == [logging.ERROR]
    assert "cooler at" not in alerts[0][1].message


def test_switched_off_checks() -> None:
    monitor = CoolingMonitor(max_power=None, max_deviation=None)
    assert not monitor.enabled
    both = CoolingReading(enabled=True, setpoint=-10.0, power=100.0, temperature=5.0)
    assert Clock(monitor).feed(both, 100) == []
    assert CoolingMonitor(max_power=None).enabled
    assert CoolingMonitor(max_deviation=None).enabled


def test_no_delay() -> None:
    assert len(CoolingMonitor(alert_after=0).update(FULL, False, 0.0)) == 1


@pytest.mark.parametrize("kwargs", [{"max_deviation": 0.0}, {"alert_after": -1.0}])
def test_invalid(kwargs: dict[str, float]) -> None:
    with pytest.raises(ValueError):
        CoolingMonitor(**kwargs)
