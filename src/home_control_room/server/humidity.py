"""Decide when the humidity of a room opens and closes a ticket. The rules are in docs/api.md.

This only calculates. The database work is in `humidity_check`.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

# A series of readings ends at a gap of this length. From then on, a sensor also counts as silent.
MAX_GAP = timedelta(minutes=10)


# With the longest duration that the limits allow.
LONGEST_SERIES = timedelta(minutes=240) + MAX_GAP


@dataclass(frozen=True, slots=True)
class Limits:
    open_above: Decimal  # %
    close_below: Decimal  # %
    minutes: int

    @property
    def duration(self) -> timedelta:
        return timedelta(minutes=self.minutes)


@dataclass(slots=True)
class Episode:
    """The time in which a ticket is open, or the part of it that the readings cover."""

    opened_at: datetime | None  # None: the ticket was already open before
    highest: Decimal  # the highest humidity, %
    closed_at: datetime | None = None  # None: the ticket stays open


def evaluate(
    readings: Iterable[tuple[datetime, Decimal]],
    limits: Limits,
    *,
    is_open: bool,
    checked_until: datetime | None = None,
    only_after: datetime | None = None,
) -> list[Episode]:
    """Go through the readings of one room in the order of their times.

    `is_open` says whether the room has an open ticket. Readings up to `checked_until` were
    already checked. They only count as the beginning of a series. Readings up to `only_after`,
    when a person closed the last ticket, do not count at all.
    """
    episodes: list[Episode] = []
    current: Episode | None = None  # the open ticket, once there is a new reading for it
    high_since = low_since = previous = None
    highest = Decimal(0)  # in the running series above the limit
    for time, humidity in readings:
        if only_after is not None and time <= only_after:
            continue
        if previous is not None and time - previous >= MAX_GAP:
            high_since = low_since = None
        previous = time

        if humidity > limits.open_above:
            highest = humidity if high_since is None else max(highest, humidity)
            high_since = high_since or time
        else:
            high_since = None
        low_since = (low_since or time) if humidity < limits.close_below else None

        if checked_until is not None and time <= checked_until:
            continue
        if is_open:
            if current is None:
                current = Episode(None, humidity)
                episodes.append(current)
            current.highest = max(current.highest, humidity)
            if low_since is not None and time - low_since >= limits.duration:
                current.closed_at = time
                current, is_open = None, False
        elif high_since is not None and time - high_since >= limits.duration:
            current = Episode(time, highest)
            episodes.append(current)
            is_open = True
    return episodes
