"""Decide when the humidity of a room opens and closes a ticket. The rules are in docs/api.md.

This only calculates. The database work is in `humidity_check`.
"""

from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

# A series of readings ends at a gap of this length. From then on, a sensor also counts as silent.
MAX_GAP = timedelta(minutes=10)

# After a person closed a ticket, a room that never became dry gets a new one only after this time.
PAUSE = timedelta(hours=12)

# How far back a check needs readings, also with the longest duration that the limits allow. The
# oldest readings that count can be from the end of a pause, which depends on the time before.
LOOK_BACK = PAUSE + timedelta(minutes=240) + MAX_GAP


@dataclass(frozen=True, slots=True)
class Limits:
    open_above: Decimal  # %
    close_below: Decimal  # %
    minutes: int

    @property
    def duration(self) -> timedelta:
        return timedelta(minutes=self.minutes)


@dataclass(frozen=True, slots=True)
class Opening:
    time: datetime
    counts_from: datetime  # the first reading that counted for the average
    highest: Decimal  # the highest humidity since then, %


@dataclass(frozen=True, slots=True)
class Closing:
    time: datetime


class _Window:
    """The readings of the last `minutes`, up to the newest one.

    A reading that is exactly `minutes` older than the newest does not count any more. So with one
    reading per minute, 30 minutes are 30 readings. Each reading is added and removed once, which
    keeps a long backlog fast. Decimal numbers have no rounding errors here.
    """

    def __init__(self, limits: Limits) -> None:
        self._limits = limits
        self.clear()

    def clear(self) -> None:
        self._readings: deque[tuple[datetime, Decimal]] = deque()
        self._total = Decimal(0)
        self._minutes = 0  # the different minutes of the clock with a reading

    def add(self, time: datetime, humidity: Decimal) -> None:
        readings = self._readings
        if not readings or _minute(readings[-1][0]) != _minute(time):
            self._minutes += 1
        readings.append((time, humidity))
        self._total += humidity
        while readings[0][0] <= time - self._limits.duration:
            first, old = readings.popleft()
            self._total -= old
            if _minute(readings[0][0]) != _minute(first):
                self._minutes -= 1

    def is_too_humid(self) -> bool:
        """Whether the average is above the limit, from enough readings."""
        begin = self._readings[-1][0] - self._limits.duration
        return (
            # There is no gap later in the window, because each gap clears it.
            self._readings[0][0] - begin < MAX_GAP
            and 2 * self._minutes >= self._limits.minutes
            and self._total > self._limits.open_above * len(self._readings)
        )

    def opening(self) -> Opening:
        highest = max(humidity for _, humidity in self._readings)
        return Opening(self._readings[-1][0], self._readings[0][0], highest)


def _minute(time: datetime) -> datetime:
    return time.replace(second=0, microsecond=0)


def evaluate(
    readings: Iterable[tuple[datetime, Decimal]],
    limits: Limits,
    *,
    is_open: bool,
    checked_until: datetime | None = None,
    only_after: datetime | None = None,
    paused_until: datetime | None = None,
) -> list[Opening | Closing]:
    """Go through the readings of one room in the order of their times.

    Return when a ticket opens or closes, in this order. `is_open` says whether the room already has
    an open one. Readings up to `checked_until` were
    already checked. They only count as part of the last `minutes`. Readings up to `only_after`,
    when a person last closed or reopened a ticket, do not count at all. Until
    `paused_until`, no ticket opens. A reading below the lower limit ends this pause earlier, and
    then the average begins with it.
    """
    events: list[Opening | Closing] = []
    window = _Window(limits)
    low_since = previous = None
    for time, humidity in readings:
        if only_after is not None and time <= only_after:
            continue
        if previous is not None and time - previous >= MAX_GAP:
            low_since = None
            window.clear()
        previous = time
        is_low = humidity < limits.close_below
        low_since = (low_since or time) if is_low else None
        if paused_until is not None and time >= paused_until:
            paused_until = None
        elif paused_until is not None and is_low:
            # Otherwise the humid readings from before could open a ticket at once.
            paused_until = None
            window.clear()
        window.add(time, humidity)

        if checked_until is not None and time <= checked_until:
            continue
        if is_open:
            if low_since is not None and time - low_since >= limits.duration:
                events.append(Closing(time))
                is_open = False
        elif paused_until is None and window.is_too_humid():
            events.append(window.opening())
            is_open = True
    return events
