"""The rules of "When tickets open and close" in docs/api.md, written as simply as possible.

This looks at all readings again and again, so it is slow. The real program must give the same
tickets. It shares no code with it.
"""

import itertools
import random
from dataclasses import dataclass
from datetime import timedelta
from fractions import Fraction

GAP = timedelta(minutes=10)
TWELVE_HOURS = timedelta(hours=12)


@dataclass
class Ticket:
    opened: object
    first: object  # the first reading that counted for the average
    highest: object = None
    closed: object = None
    by_person: bool = False
    reopened: object = None


def expected_tickets(readings, limits, actions=()):
    """`actions` are (time, "close" or "reopen") of a person, in order.

    A person can only close an open ticket, and only reopen the newest one while none is open.
    Return the tickets, and the actions that were possible.
    """
    tickets, done, actions = [], [], list(actions)
    length = timedelta(minutes=limits.minutes)
    for number, (now, _) in enumerate(readings):
        while actions and actions[0][0] < now:
            time, action = actions.pop(0)
            if tickets and (action == "close") == (tickets[-1].closed is None):
                if action == "close":
                    tickets[-1].closed, tickets[-1].by_person = time, True
                else:
                    tickets[-1].closed, tickets[-1].reopened = None, time
                done.append((time, action))
        past = readings[: number + 1]
        last = tickets[-1] if tickets else None
        if last and last.closed is None:
            after = last.reopened
            if _is_dry(past, limits, now - length, after):
                last.closed, last.by_person = now, False
            continue
        closed = last.closed if last and last.by_person else None
        counting = [one for one in past if closed is None or one[0] > closed]
        if closed is not None:
            pause = [one for one in counting if one[0] - closed < TWELVE_HOURS]
            dry = [time for time, value in pause if value < limits.close_below]
            if dry:
                counting = [one for one in counting if one[0] >= dry[0]]
            elif now - closed < TWELVE_HOURS:
                continue
        window = [one for one in counting if one[0] > now - length]
        if not _is_complete(window, now - length, limits.minutes):
            continue
        if sum(Fraction(value) for _, value in window) / len(window) <= limits.open_above:
            continue
        tickets.append(Ticket(now, window[0][0]))
    for one in tickets:
        one.highest = max(
            value
            for time, value in readings
            if time >= one.first and (one.closed is None or time <= one.closed)
        )
    return tickets, done


def _is_dry(past, limits, begin, after):
    """Whether a series of low readings without a gap goes back to `begin`."""
    later = None
    for time, humidity in reversed(past):
        if humidity >= limits.close_below or (after is not None and time <= after):
            return False
        if later is not None and later - time >= GAP:
            return False
        if time <= begin:
            return True
        later = time
    return False


def _is_complete(window, begin, minutes):
    times = [begin, *(time for time, _ in window)]
    if any(later - time >= GAP for time, later in itertools.pairwise(times)):
        return False
    with_reading = {time.strftime("%Y-%m-%d %H:%M") for time, _ in window}
    return len(with_reading) >= Fraction(minutes, 2)


def random_readings(rng: random.Random, start, hours, decimal):
    """Return readings around the usual limits, with all kinds of gaps and irregular times."""
    time, readings, level, humidity = start, [], 65.0, 65.0
    loss = 0.0
    while time < start + timedelta(hours=hours):
        if rng.random() < 0.01:
            level = rng.choice([45, 55, 59, 61, 64, 66, 70, 85])
        if rng.random() < 0.01:
            loss = rng.choice([0, 0, 0, 0.4, 0.6])
        humidity += 0.2 * (level - humidity) + rng.gauss(0, 0.8)
        if rng.random() >= loss:
            readings.append((time, decimal(str(round(min(max(humidity, 0), 99), 1)))))
        time += timedelta(seconds=60 + rng.choice([0, 0, 0, -0.5, 0.5, 13, -40]))
        if rng.random() < 0.004:
            time += timedelta(minutes=rng.choice([4, 8, 9, 10, 11, 25, 70]))
    return readings
