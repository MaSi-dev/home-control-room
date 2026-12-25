"""Reject readings that jump too far, because somebody may have sent them.

A Bluetooth address can be imitated too, so this is a second barrier. It stops readings that do
not fit to the ones before. It cannot recognise false readings that stay close to the real ones.

docs/decisions/0005-imitated-sensors.md explains the limits.
"""

from dataclasses import dataclass
from enum import Enum, auto

from home_control_room.collectors.govee.decoder import Reading

# A reading may differ by the step, plus this much for each minute without data.
TEMPERATURE_STEP = 8.0  # °C
TEMPERATURE_PER_MINUTE = 3.0  # °C
HUMIDITY_STEP = 20.0  # %
HUMIDITY_PER_MINUTE = 10.0  # %

# Changed values that stay for this time are real, for example in another room. After the same
# time without any data, nearly every value is possible, so the old one says nothing any more.
CONFIRM_TIME = 600.0  # seconds
# If somebody imitates the sensor at the start, both kinds of data arrive within this time.
START_PERIOD = 60.0  # seconds


class Verdict(Enum):
    ACCEPTED = auto()
    # Accepted: the changed values have stayed for a long time.
    NEW_STATE = auto()
    REJECTED = auto()
    # Rejected, and the few readings before it may be the false ones just as well.
    DISPUTED = auto()


@dataclass(slots=True)
class _Series:
    """Readings that fit together. Only the last one is kept."""

    last: Reading
    first_at: float
    last_at: float

    def fits(self, reading: Reading, at: float) -> bool:
        minutes = (at - self.last_at) / 60
        # Rounded, because 20.3 - 0.3 is not exactly 20 for a computer.
        temperature = round(abs(reading.temperature - self.last.temperature), 1)
        humidity = round(abs(reading.humidity - self.last.humidity), 1)
        return (
            temperature <= TEMPERATURE_STEP + TEMPERATURE_PER_MINUTE * minutes
            and humidity <= HUMIDITY_STEP + HUMIDITY_PER_MINUTE * minutes
        )

    def add(self, reading: Reading, now: float) -> None:
        self.last = reading
        self.last_at = now


class PlausibilityCheck:
    """Compares the readings of one sensor. All times are from a monotonic clock."""

    def __init__(self) -> None:
        self._trusted: _Series | None = None
        # Rejected readings that fit together. They replace the trusted ones if they stay.
        self._rival: _Series | None = None
        # Time of the first reading after the last trusted one that did not fit to it.
        self._contradicted_at: float | None = None

    def check(self, reading: Reading, now: float) -> Verdict:
        self._forget_old(now)
        trusted, rival = self._trusted, self._rival
        if trusted is None and rival is None:
            self._trusted, self._contradicted_at = _Series(reading, now, now), None
            return Verdict.ACCEPTED

        # The limit grows only while there is no data at all. If it also grew during rejected
        # data, an imitator would only have to wait for a few minutes.
        if self._contradicted_at is None:
            self._contradicted_at = now
        if trusted and trusted.fits(reading, self._contradicted_at):
            trusted.add(reading, now)
            self._rival = self._contradicted_at = None
            return Verdict.ACCEPTED

        if rival and rival.fits(reading, now):
            rival.add(reading, now)
        else:
            rival = self._rival = _Series(reading, now, now)
        if now - rival.first_at >= CONFIRM_TIME:
            self._trusted, self._rival, self._contradicted_at = rival, None, None
            return Verdict.NEW_STATE
        if trusted and trusted.last_at - trusted.first_at < START_PERIOD:
            # Too early to know who is real. Now the one that stays alone for a time wins.
            self._trusted = None
            return Verdict.DISPUTED
        return Verdict.REJECTED

    def _forget_old(self, now: float) -> None:
        if self._rival and now - self._rival.last_at >= CONFIRM_TIME:
            self._rival = None
        if self._trusted and not self._rival and now - self._trusted.last_at >= CONFIRM_TIME:
            self._trusted = None
