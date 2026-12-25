"""Turn sensor advertisements into regular JSON lines and warnings.

This module knows nothing about Bluetooth. Real and simulated sources both call
`Collector.handle`, so they run through the same code.
"""

import asyncio
import json
import logging
import time
from collections.abc import Callable, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import UTC, datetime

from home_control_room.collectors.govee.decoder import DecodeError, Reading, decode
from home_control_room.systemd import notify_ready

REPORT_INTERVAL = 60.0  # seconds
SILENCE_LIMIT = 600.0  # seconds
# A faulty sensor counts as repaired after this time without invalid data. Shorter faults
# in a row are one fault, so they cannot fill the log.
FAULT_LIMIT = 600.0  # seconds

# Called with the Bluetooth name, the 0xEC88 manufacturer data and the RSSI in dBm.
AdvertisementHandler = Callable[[str, bytes, int], None]
# A source yields a function that raises an error if the source no longer works.
SourceCheck = Callable[[], None]
Source = Callable[[AdvertisementHandler], AbstractAsyncContextManager[SourceCheck]]

logger = logging.getLogger(__name__)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _print_line(line: str) -> None:
    print(line, flush=True)


@dataclass(slots=True)
class _Sensor:
    name_ending: str
    room: str
    last_seen: float  # monotonic time; the start time until the first advertisement
    seen: bool = False
    silent: bool = False
    faulty: bool = False
    last_fault: float = 0.0  # monotonic time of the latest invalid data
    received: int = 0  # new advertisements since the last report, for debugging
    # Latest valid reading since the last report, or None if there was none.
    pending: tuple[datetime, Reading, int] | None = None


class Collector:
    """Keep the latest reading of each configured sensor and report it regularly."""

    def __init__(
        self,
        sensors: Mapping[str, str],
        *,
        output: Callable[[str], None] = _print_line,
        report_interval: float = REPORT_INTERVAL,
        silence_limit: float = SILENCE_LIMIT,
        monotonic: Callable[[], float] = time.monotonic,
        utc_now: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._output = output
        self._report_interval = report_interval
        self._silence_limit = silence_limit
        # Intervals use the monotonic clock: the Pi may correct its wall clock after boot.
        self._monotonic = monotonic
        self._utc_now = utc_now
        start = monotonic()
        self._last_report = start
        self._next_report = start + report_interval
        self._sensors = [_Sensor(ending, room, start) for ending, room in sensors.items()]

    def handle(self, name: str, payload: bytes, rssi: int) -> None:
        """Process one received advertisement. Unknown sensors are ignored."""
        sensor = next((s for s in self._sensors if name.endswith(s.name_ending)), None)
        if sensor is None:
            return

        now = self._monotonic()
        # The limit may have passed since the last tick, so check before resetting the time.
        self._check_silence(sensor, now)
        # Every advertisement counts as a sign of life, even if the values are unchanged.
        sensor.last_seen = now
        sensor.received += 1
        sensor.seen = True
        if sensor.silent:
            sensor.silent = False
            logger.info("%s: sensor is back", sensor.room)

        try:
            reading = decode(payload)
        except DecodeError as error:
            sensor.last_fault = now
            if not sensor.faulty:
                sensor.faulty = True
                logger.warning("%s: ignoring invalid sensor data: %s", sensor.room, error)
            return
        if sensor.faulty and now - sensor.last_fault >= FAULT_LIMIT:
            sensor.faulty = False
            logger.info("%s: sensor data has been valid again for 10 minutes", sensor.room)
        sensor.pending = (self._utc_now(), reading, rssi)

    def tick(self) -> None:
        """Report and check for silent sensors if it is time. Call this about once a second."""
        now = self._monotonic()
        if now >= self._next_report:
            self._report()
            self._log_statistics(now)
            # Keep a steady rhythm, but skip intervals that were missed completely.
            missed = (now - self._next_report) // self._report_interval
            self._next_report += (missed + 1) * self._report_interval
        for sensor in self._sensors:
            self._check_silence(sensor, now)

    def _report(self) -> None:
        for sensor in self._sensors:
            if sensor.pending is None:
                continue
            received_at, reading, rssi = sensor.pending
            sensor.pending = None
            self._output(
                json.dumps(
                    {
                        "time": received_at.isoformat(timespec="seconds").replace("+00:00", "Z"),
                        "room": sensor.room,
                        "temperature": reading.temperature,
                        "humidity": reading.humidity,
                        "battery": reading.battery,
                        "rssi": rssi,
                    },
                    ensure_ascii=False,
                )
            )

    def _log_statistics(self, now: float) -> None:
        """Log how often each sensor was received. Names and addresses stay out of the log."""
        for sensor in self._sensors:
            logger.debug(
                "%s: %d new advertisements in %.0f s, %s %.1f s ago",
                sensor.room,
                sensor.received,
                now - self._last_report,
                "last one" if sensor.seen else "none since the start",
                now - sensor.last_seen,
            )
            sensor.received = 0
        self._last_report = now

    def _check_silence(self, sensor: _Sensor, now: float) -> None:
        if sensor.silent or now - sensor.last_seen < self._silence_limit:
            return
        sensor.silent = True
        minutes = self._silence_limit / 60
        if sensor.seen:
            logger.warning("%s: sensor has been silent for %g minutes", sensor.room, minutes)
        else:
            logger.warning(
                "%s: sensor has not been seen since the start %g minutes ago", sensor.room, minutes
            )


async def run(collector: Collector, source: Source, *, tick_interval: float = 1.0) -> None:
    """Feed the collector from the source until the task is cancelled or the source fails."""
    async with source(collector.handle) as check_source:
        notify_ready()
        while True:
            await asyncio.sleep(tick_interval)
            check_source()
            collector.tick()
