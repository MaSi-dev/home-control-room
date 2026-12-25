"""Turn sensor advertisements into regular JSON lines and warnings.

This module knows nothing about Bluetooth. Real and simulated sources both use the `Receiver`
below, so they run through the same code.
"""

import asyncio
import json
import logging
import time
from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Protocol

from home_control_room.collectors.govee.config import SensorConfig
from home_control_room.collectors.govee.decoder import DecodeError, Reading, decode
from home_control_room.collectors.govee.plausibility import (
    CONFIRM_TIME,
    PlausibilityCheck,
    Verdict,
)
from home_control_room.systemd import notify_ready

REPORT_INTERVAL = 60.0  # seconds
SILENCE_LIMIT = 600.0  # seconds
# A faulty sensor counts as repaired after this time without invalid data. Shorter faults
# in a row are one fault, so they cannot fill the log.
FAULT_LIMIT = 600.0  # seconds
# In the same way, rejected readings are one incident until there were none for this time.
INCIDENT_LIMIT = 600.0  # seconds
# The server learns about rejected readings at most this often for each room.
REJECTION_INTERVAL = 60.0  # seconds

# Why a reading was rejected. The server gets these words.
WRONG_ADDRESS = "address"
JUMP = "jump"


class Receiver(Protocol):
    """What a source of advertisements uses. The collector implements it."""

    def identify(self, name: str, address: str) -> str | None:
        """Return the room of the sensor, or None if the data must be ignored completely.

        Call this for each advertisement, before anything is remembered about its sender.
        """

    def room_at(self, address: str) -> str | None:
        """Return the room of the sensor with this address, whatever name it uses now."""

    def handle(self, room: str, payload: bytes, rssi: int) -> None:
        """Process the 0xEC88 manufacturer data and the signal strength in dBm."""


# A source yields a function that raises an error if the source no longer works.
SourceCheck = Callable[[], None]
Source = Callable[[Receiver], AbstractAsyncContextManager[SourceCheck]]

logger = logging.getLogger(__name__)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _text(time: datetime) -> str:
    return time.isoformat(timespec="seconds").replace("+00:00", "Z")


def print_line(line: str) -> None:
    print(line, flush=True)


@dataclass(slots=True)
class _Sensor:
    config: SensorConfig
    last_seen: float  # monotonic time; the start time until the first advertisement
    seen: bool = False
    silent: bool = False
    faulty: bool = False
    last_fault: float = 0.0  # monotonic time of the latest invalid data
    received: int = 0  # new advertisements since the last report, for debugging
    # Latest valid reading since the last report, or None if there was none.
    pending: tuple[datetime, Reading, int] | None = None
    plausibility: PlausibilityCheck = field(default_factory=PlausibilityCheck)
    # For each reason: monotonic time of the latest rejected data.
    last_rejected: dict[str, float] = field(default_factory=dict)
    # Latest rejection that the server does not know yet.
    rejection: tuple[datetime, str] | None = None
    rejection_sent: float | None = None  # monotonic time

    @property
    def room(self) -> str:
        return self.config.room


class Collector:
    """Keep the latest reading of each configured sensor and report it regularly."""

    def __init__(
        self,
        sensors: Sequence[SensorConfig],
        *,
        output: Callable[[str], None] = print_line,
        # Returns False if the message cannot be sent now. It is then tried again.
        send_rejection: Callable[[str], bool] = lambda line: True,
        report_interval: float = REPORT_INTERVAL,
        silence_limit: float = SILENCE_LIMIT,
        monotonic: Callable[[], float] = time.monotonic,
        utc_now: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._output = output
        self._send_rejection = send_rejection
        self._report_interval = report_interval
        self._silence_limit = silence_limit
        # Intervals use the monotonic clock: the Pi may correct its wall clock after boot.
        self._monotonic = monotonic
        self._utc_now = utc_now
        start = monotonic()
        self._last_report = start
        self._next_report = start + report_interval
        self._sensors = {config.room: _Sensor(config, start) for config in sensors}

    def identify(self, name: str, address: str) -> str | None:
        """See `Receiver`. Data from a wrong address is not even a sign of life."""
        for sensor in self._sensors.values():
            if name.endswith(sensor.config.name_ending):
                if address.upper() == sensor.config.address:
                    return sensor.room
                self._reject(sensor, WRONG_ADDRESS, self._monotonic())
                return None
        return None

    def room_at(self, address: str) -> str | None:
        """See `Receiver`."""
        for sensor in self._sensors.values():
            if address.upper() == sensor.config.address:
                return sensor.room
        return None

    def handle(self, room: str, payload: bytes, rssi: int) -> None:
        """See `Receiver`."""
        sensor = self._sensors[room]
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

        verdict = sensor.plausibility.check(reading, now)
        if verdict is Verdict.DISPUTED:
            sensor.pending = None
        if verdict in (Verdict.REJECTED, Verdict.DISPUTED):
            self._reject(sensor, JUMP, now)
            return
        if verdict is Verdict.NEW_STATE:
            logger.info(
                "%s: the changed values stayed for %g minutes. They are accepted now",
                sensor.room,
                CONFIRM_TIME / 60,
            )
        sensor.pending = (self._utc_now(), reading, rssi)

    def _reject(self, sensor: _Sensor, reason: str, now: float) -> None:
        """Note rejected data. Its values, name and address must not get into any message."""
        before = sensor.last_rejected.get(reason)
        sensor.last_rejected[reason] = now
        sensor.rejection = (self._utc_now(), reason)
        if before is not None and now - before < INCIDENT_LIMIT:
            return
        if reason == WRONG_ADDRESS:
            logger.warning(
                "%s: another device uses the name of this sensor. Its data is ignored. If the "
                "real readings are missing, check the address in the config file",
                sensor.room,
            )
        else:
            logger.warning(
                "%s: ignoring readings that jump too far. They may be false", sensor.room
            )

    def tick(self) -> None:
        """Report and check for silent sensors if it is time. Call this about once a second."""
        now = self._monotonic()
        if now >= self._next_report:
            self._report()
            self._log_statistics(now)
            # Keep a steady rhythm, but skip intervals that were missed completely.
            missed = (now - self._next_report) // self._report_interval
            self._next_report += (missed + 1) * self._report_interval
        for sensor in self._sensors.values():
            self._check_silence(sensor, now)
            self._report_rejection(sensor, now)

    def _report_rejection(self, sensor: _Sensor, now: float) -> None:
        """Tell the server that readings were rejected, but not too often."""
        if sensor.rejection is None:
            return
        if sensor.rejection_sent is not None and now - sensor.rejection_sent < REJECTION_INTERVAL:
            return
        rejected_at, reason = sensor.rejection
        line = {"time": _text(rejected_at), "room": sensor.room, "reason": reason}
        if self._send_rejection(json.dumps(line, ensure_ascii=False)):
            sensor.rejection = None
            sensor.rejection_sent = now

    def _report(self) -> None:
        for sensor in self._sensors.values():
            if sensor.pending is None:
                continue
            received_at, reading, rssi = sensor.pending
            sensor.pending = None
            self._output(
                json.dumps(
                    {
                        "time": _text(received_at),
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
        for sensor in self._sensors.values():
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
    async with source(collector) as check_source:
        notify_ready()
        while True:
            await asyncio.sleep(tick_interval)
            check_source()
            collector.tick()
