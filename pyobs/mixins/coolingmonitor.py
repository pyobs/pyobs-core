from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from pyobs.utils.coolingmonitor import CoolingMonitor, CoolingReading
from pyobs.utils.publisher import Publisher
from pyobs.utils.time import Time

log = logging.getLogger(__name__)


class CoolingMonitorMixin:
    """Mixin for cooled cameras that warns if the cooling has a problem, and optionally logs its values.

    * WARNING, if the cooler runs at its limit. There is no reserve left if it gets warmer outside.
    * ERROR, if the sensor is off its setpoint. Darks and science frames don't match anymore.

    Both only after they have lasted for a while, and not while cooling is off or the setpoint is being ramped. See
    :class:`~pyobs.utils.coolingmonitor.CoolingMonitor`.

    With ``cooling_publisher``, each reading is also published, e.g. to InfluxDB. Wrap a publisher that writes to a
    server in a :class:`~pyobs.utils.publisher.BufferedPublisher`. A ``CsvPublisher`` is only for short tests, since it
    writes the whole file again with each reading::

        cooling_publisher:
          class: pyobs.utils.publisher.BufferedPublisher
          publisher:
            class: pyobs.utils.publisher.InfluxPublisher
            url: "http://localhost:8086"
            org: my-org
            bucket: cameras
            token: my-token
            measurement: my-camera

    Drivers with a :class:`~pyobs.mixins.CoolingRampMixin` need nothing else, its hooks are used for reading. Put this
    mixin behind it in the bases, before the camera base class. Others implement ``_read_cooling()``, and so do those
    that have more values to log.
    """

    __module__ = "pyobs.mixins"

    def __init__(
        self,
        cooling_max_power: float | None = 95.0,
        cooling_max_deviation: float | None = 1.0,
        cooling_alert_after: float = 600.0,
        cooling_monitor_interval: float = 60.0,
        cooling_publisher: Publisher | dict[str, Any] | None = None,
        **kwargs: Any,
    ):
        """Creates the mixin.

        Args:
            cooling_max_power: Cooler power in percent from which on to warn, None for no check.
            cooling_max_deviation: Maximum difference between sensor temperature and setpoint in degC, None for no
                check.
            cooling_alert_after: Time in seconds that a problem has to last before it is reported.
            cooling_monitor_interval: Time between two readings in seconds.
            cooling_publisher: Publisher for the readings, None for no logging.
        """
        super().__init__(**kwargs)

        if cooling_monitor_interval <= 0:
            raise ValueError("cooling_monitor_interval must be positive.")

        self._cooling_monitor = CoolingMonitor(cooling_max_power, cooling_max_deviation, cooling_alert_after)
        self._cooling_monitor_interval = cooling_monitor_interval
        self._cooling_publisher: Publisher | None = None
        self._cooling_publisher_failed = False
        if cooling_publisher is not None:
            self._cooling_publisher = self.add_child_object(cooling_publisher, Publisher)  # type: ignore[attr-defined]

        # don't bother the camera if nobody wants to know
        if self._cooling_monitor.enabled or self._cooling_publisher is not None:
            self.add_background_task(self._cooling_monitor_loop, True)  # type: ignore[attr-defined]

    async def _read_cooling(self) -> CoolingReading:
        """Reads the current values from the camera. Uses the hooks of CoolingRampMixin by default."""
        enabled, setpoint, power = await self._get_cooling_hardware()  # type: ignore[attr-defined]
        temperature = await self._get_sensor_temperature()  # type: ignore[attr-defined]
        return CoolingReading(enabled=enabled, setpoint=setpoint, power=power, temperature=temperature)

    async def _cooling_monitor_loop(self) -> None:
        while True:
            # wait first, the camera is not open yet when the task starts
            await asyncio.sleep(self._cooling_monitor_interval)
            await self._cooling_monitor_tick()

    async def _cooling_monitor_tick(self) -> None:
        """Takes one reading, reports problems and publishes the values."""
        try:
            reading = await self._read_cooling()
        except Exception as e:
            # the drivers poll the camera as well and already warn about this
            log.debug("Could not read the cooling for the monitor: %s", e)
            return

        ramping = bool(getattr(self, "cooling_ramping", False))
        for alert in self._cooling_monitor.update(reading, ramping, time.monotonic()):
            log.log(alert.level, "%s", alert.message)

        if self._cooling_publisher is not None:
            await self._publish_cooling_reading(self._cooling_publisher, reading, ramping)

    async def _publish_cooling_reading(self, publisher: Publisher, reading: CoolingReading, ramping: bool) -> None:
        values = {
            **reading.extra,
            "time": Time.now().isot,
            "enabled": reading.enabled,
            "ramping": ramping,
            "setpoint": reading.setpoint,
            "power": reading.power,
            "temperature": reading.temperature,
        }
        try:
            await publisher(**values)
        except Exception as e:
            # only once, not with every reading
            if not self._cooling_publisher_failed:
                log.warning("Could not publish the cooling values: %s", e)
            self._cooling_publisher_failed = True
        else:
            if self._cooling_publisher_failed:
                log.info("Publishing the cooling values works again.")
            self._cooling_publisher_failed = False


__all__ = ["CoolingMonitorMixin"]
