"""Reject readings that jump too far, because somebody may have sent them.

A Bluetooth address can be imitated too, so this is a second barrier. It stops readings that do
not fit to the ones before. It cannot recognise false readings that stay close to the real ones.

docs/decisions/0005-imitated-sensors.md explains the limits.
"""

from collections import deque
from dataclasses import dataclass
from enum import Enum, auto

from home_control_room.collectors.govee.decoder import Reading

# A reading may differ by the step from every accepted reading of the last 10 minutes, plus this
# much for each minute since then. So many small steps cannot get further than one large step.
TEMPERATURE_STEP = 8.0  # °C
TEMPERATURE_PER_MINUTE = 3.0  # °C
HUMIDITY_STEP = 20.0  # %
HUMIDITY_PER_MINUTE = 10.0  # %

# Changed values that stay for this time are real, for example in another room. After the same
# time without any data, nearly every value is possible, so the old one says nothing any more.
CONFIRM_TIME = 600.0  # seconds
# If somebody imitates the sensor at the start, both kinds of data arrive within this time.
START_PERIOD = 60.0  # seconds

# Of the accepted readings, only the extremes of each 10 seconds are kept. So a flood needs no
# memory. Their age counts from the last reading in these seconds, which is a little too strict.
HISTORY = 600.0  # seconds
SLOT = 10.0  # seconds

# A rejected reading is near the accepted ones if it exceeds their range by no more than this.
NEAR_TEMPERATURE = 2.0  # °C
NEAR_HUMIDITY = 5.0  # %


class Verdict(Enum):
    ACCEPTED = auto()
    # Accepted: the changed values have stayed for a long time.
    NEW_STATE = auto()
    REJECTED = auto()
    # Rejected, and the accepted readings before it may be the false ones just as well.
    DISPUTED = auto()


def _above(value: float, other: float) -> float:
    # Rounded, because 20.3 - 0.3 is not exactly 20 for a computer.
    return round(value - other, 1)


@dataclass(slots=True)
class _Slot:
    """The extremes of the readings of a few seconds."""

    start: float
    last_at: float
    coldest: float
    warmest: float
    driest: float
    wettest: float

    def add(self, reading: Reading, now: float) -> None:
        self.last_at = now
        self.coldest = min(self.coldest, reading.temperature)
        self.warmest = max(self.warmest, reading.temperature)
        self.driest = min(self.driest, reading.humidity)
        self.wettest = max(self.wettest, reading.humidity)

    def allows(self, reading: Reading, at: float) -> bool:
        """Return whether the reading fits to all readings of these seconds."""
        minutes = (at - self.last_at) / 60
        temperature_limit = TEMPERATURE_STEP + TEMPERATURE_PER_MINUTE * minutes
        humidity_limit = HUMIDITY_STEP + HUMIDITY_PER_MINUTE * minutes
        return (
            _above(reading.temperature, self.coldest) <= temperature_limit
            and _above(self.warmest, reading.temperature) <= temperature_limit
            and _above(reading.humidity, self.driest) <= humidity_limit
            and _above(self.wettest, reading.humidity) <= humidity_limit
        )


class _Series:
    """Readings that fit together."""

    def __init__(self, reading: Reading, now: float) -> None:
        self.first_at = now
        self._slots: deque[_Slot] = deque()
        self.add(reading, now)

    @property
    def last_at(self) -> float:
        return self._slots[-1].last_at

    def fits(self, reading: Reading, at: float) -> bool:
        return all(slot.allows(reading, at) for slot in self._slots)

    def was_near(self, reading: Reading) -> bool:
        """Return whether the readings of the last 10 minutes were here, or came past here."""
        return (
            _above(reading.temperature, max(slot.warmest for slot in self._slots))
            <= NEAR_TEMPERATURE
            and _above(min(slot.coldest for slot in self._slots), reading.temperature)
            <= NEAR_TEMPERATURE
            and _above(reading.humidity, max(slot.wettest for slot in self._slots)) <= NEAR_HUMIDITY
            and _above(min(slot.driest for slot in self._slots), reading.humidity) <= NEAR_HUMIDITY
        )

    def add(self, reading: Reading, now: float) -> None:
        while self._slots and now - self._slots[0].last_at > HISTORY:
            self._slots.popleft()
        if self._slots and now - self._slots[-1].start < SLOT:
            self._slots[-1].add(reading, now)
        else:
            temperature, humidity = reading.temperature, reading.humidity
            self._slots.append(_Slot(now, now, temperature, temperature, humidity, humidity))


class PlausibilityCheck:
    """Compares the readings of one sensor. All times are from a monotonic clock."""

    def __init__(self) -> None:
        self._trusted: _Series | None = None
        # Rejected readings that fit together. They replace the trusted ones if they stay.
        self._rival: _Series | None = None
        # Time of the first reading after the last trusted one that did not fit.
        self._contradicted_at: float | None = None

    def check(self, reading: Reading, now: float) -> Verdict:
        self._forget_old(now)
        trusted, rival = self._trusted, self._rival
        if trusted is None and rival is None:
            self._trusted, self._contradicted_at = _Series(reading, now), None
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
            rival = self._rival = _Series(reading, now)
        if now - rival.first_at >= CONFIRM_TIME:
            self._trusted, self._rival, self._contradicted_at = rival, None, None
            return Verdict.NEW_STATE
        if trusted and (
            trusted.last_at - trusted.first_at < START_PERIOD or trusted.was_near(reading)
        ):
            # Nobody can know who is real: it is too early, or false readings have moved the
            # trusted ones away from the real ones in small steps, so that these are rejected
            # now. From here on, only readings that stay alone for a time can win.
            self._trusted = None
            return Verdict.DISPUTED
        return Verdict.REJECTED

    def _forget_old(self, now: float) -> None:
        if self._rival and now - self._rival.last_at >= CONFIRM_TIME:
            self._rival = None
        if self._trusted and not self._rival and now - self._trusted.last_at >= CONFIRM_TIME:
            self._trusted = None
