"""Whole invented days with one reading per minute: which tickets do people get to see?

The normal limits apply: a ticket opens when the average of 30 minutes is above 65 %, and closes
after 30 minutes below 60 %. Each day has slightly noisy values. It is tested with several kinds of
noise, so the expected times are short ranges.
"""

import itertools
import random
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from support.naive_tickets import expected_tickets

from home_control_room.server.humidity import Limits, evaluate

MIDNIGHT = datetime(2031, 1, 10, tzinfo=UTC)
LIMITS = Limits(Decimal(65), Decimal(60), 30)
DAY = 24 * 60
STAYS_OPEN = None

pytestmark = pytest.mark.parametrize("noise", range(5))


def minute_of(clock):
    hours, minutes = clock.split(":")
    return int(hours) * 60 + int(minutes)


def simulate(noise, usual, *events, strength=0.3):
    """Return the humidity of each minute.

    An event is (from, until, goal, speed). In this time, the humidity moves towards the goal:
    with a speed of 0.1, it covers a tenth of the rest in each minute. Otherwise it slowly returns
    to what is usual in the room.
    """
    rng = random.Random(noise)  # noqa: S311
    plan = [(usual, 0.03)] * DAY
    for start, end, goal, speed in events:
        first, last = minute_of(start), minute_of(end)
        plan[first:last] = [(goal, speed)] * (last - first)
    humidity, day = usual, []
    for goal, speed in plan:
        humidity += speed * (goal - humidity)
        day.append(round(humidity + rng.gauss(0, strength), 1))
    return day


def shower(start, end):
    return (start, end, 90, 0.25)


def tickets_of(day, *silent, every=1):
    """Return the tickets as (minute of the opening, minute of the closing).

    `silent` are times without readings. With `every=3`, only each third reading arrives.
    """
    gaps = [range(minute_of(start), minute_of(end)) for start, end in silent]
    readings = [
        (MIDNIGHT + timedelta(minutes=minute), Decimal(str(humidity)))
        for minute, humidity in enumerate(day)
        if minute % every == 0 and not any(minute in gap for gap in gaps)
    ]
    times = [event.time for event in evaluate(readings, LIMITS, is_open=False)]
    found = list(itertools.zip_longest(times[::2], times[1::2]))  # they open and close in turn
    # The simplest possible program agrees.
    simple, _ = expected_tickets(readings, LIMITS)
    assert found == [(one.opened, one.closed) for one in simple]
    return [tuple(time and (time - MIDNIGHT) // timedelta(minutes=1) for time in one)
            for one in found]  # fmt: skip


def expect(tickets, *expected):
    """Compare with one (opened, closed) for each ticket, both as (earliest, latest)."""
    assert len(tickets) == len(expected), tickets
    for ticket, ranges in zip(tickets, expected, strict=True):
        for time, limits in zip(ticket, ranges, strict=True):
            if limits is STAYS_OPEN:
                assert time is None
            else:
                earliest, latest = map(minute_of, limits)
                assert time is not None
                assert earliest <= time <= latest, f"{time // 60}:{time % 60:02}"


# --- Showers. The bathroom usually has 55 % ---


def test_a_shower_with_a_wide_open_window_afterwards(noise):
    """10 minutes of shower are enough for a ticket. It closes half an hour after the airing."""
    airing = ("7:10", "7:25", 35, 0.15)
    day = simulate(noise, 55, shower("7:00", "7:10"), airing)
    expect(tickets_of(day), [("7:10", "7:13"), ("7:43", "7:47")])


def test_a_short_shower_with_a_wide_open_window_opens_no_ticket(noise):
    airing = ("7:05", "7:20", 35, 0.15)
    assert tickets_of(simulate(noise, 55, shower("7:00", "7:05"), airing)) == []


def test_a_shower_with_an_open_door_afterwards(noise):
    """The bathroom dries by itself, and the ticket closes about one and a half hours later."""
    day = simulate(noise, 55, shower("7:00", "7:10"))
    expect(tickets_of(day), [("7:10", "7:13"), ("8:28", "8:48")])


def test_a_shower_without_airing(noise):
    """One ticket for hours, and not a new one each time that the humidity moves a bit."""
    closed_door = ("7:10", "20:00", 55, 0.012)
    day = simulate(noise, 55, shower("7:00", "7:10"), closed_door)
    expect(tickets_of(day), [("7:10", "7:13"), ("10:10", "10:50")])


def test_two_showers_on_one_day_are_two_tickets(noise):
    day = simulate(noise, 55, shower("7:00", "7:10"), shower("19:00", "19:10"))
    expect(
        tickets_of(day),
        [("7:10", "7:13"), ("8:28", "8:48")],
        [("19:10", "19:13"), ("20:28", "20:48")],
    )


def test_two_showers_one_after_the_other_are_one_ticket(noise):
    day = simulate(noise, 55, shower("7:00", "7:10"), shower("7:25", "7:35"))
    expect(tickets_of(day), [("7:10", "7:13"), ("8:55", "9:20")])


# --- A window in winter: dry air from outside ---


def test_airing_a_normal_room_opens_no_ticket(noise):
    airings = [(f"{hour}:00", f"{hour}:15", 30, 0.1) for hour in (7, 13, 20)]
    day = simulate(noise, 52, *airings)
    assert min(day) < 40
    assert tickets_of(day) == []


def test_a_short_airing_does_not_close_the_ticket_of_a_damp_room(noise):
    """The air is dry for some minutes, but the walls are not."""
    day = simulate(noise, 70, ("12:00", "12:10", 30, 0.1), ("12:10", "13:00", 70, 0.15))
    assert min(day) < 50
    expect(tickets_of(day), [("0:21", "0:21"), STAYS_OPEN])


def test_a_long_airing_closes_the_ticket_and_the_damp_room_gets_another(noise):
    day = simulate(noise, 70, ("12:00", "13:00", 40, 0.1))
    expect(
        tickets_of(day),
        [("0:21", "0:21"), ("12:33", "12:37")],
        [("14:10", "14:45"), STAYS_OPEN],
    )


# --- A damp room ---


def test_a_damp_room_has_one_ticket_for_the_whole_day(noise):
    expect(tickets_of(simulate(noise, 70)), [("0:21", "0:21"), STAYS_OPEN])


def test_a_room_that_slowly_becomes_damp(noise):
    """From 50 % to 75 % in ten hours. One ticket, soon after the humidity passes 65 %."""
    day = simulate(noise, 50, ("6:00", "24:00", 50, 0))
    day = [value + min(max(minute - 6 * 60, 0) / 24, 25) for minute, value in enumerate(day)]
    expect(tickets_of(day), [("12:08", "12:22"), STAYS_OPEN])


# --- Values around the limit ---


def wave(noise, middle):
    """The humidity goes 3 % up and down every 20 minutes, for example with a heating."""
    rng = random.Random(noise)  # noqa: S311
    steps = [0, 1, 2, 3, 3, 3, 3, 2, 1, 0]
    steps += [-step for step in steps]
    return [round(middle + steps[m % 20] + rng.gauss(0, 0.3), 1) for m in range(DAY)]


def test_values_around_the_limit_open_a_ticket_if_their_average_is_above_it(noise):
    """With the first version of the rule, one reading at the limit prevented the ticket."""
    day = wave(noise, 65.6)
    assert all(min(day[start : start + 20]) < 65 for start in range(DAY - 20))
    ((opened, closed),) = tickets_of(day)
    assert opened < 60
    assert closed is None


def test_values_around_the_limit_open_no_ticket_if_their_average_is_below_it(noise):
    day = wave(noise, 64)
    assert all(max(day[start : start + 20]) > 65 for start in range(DAY - 20))
    assert tickets_of(day) == []


def test_exactly_the_limit_all_day_opens_no_ticket(noise):
    assert tickets_of(simulate(noise, 65, strength=0)) == []


def test_a_room_between_the_two_limits_keeps_its_ticket(noise):
    """It opens and closes only once, although the values move around 60 % and 65 %."""
    day = simulate(noise, 62, ("8:00", "9:00", 72, 0.1), ("18:00", "22:00", 55, 0.05))
    expect(tickets_of(day), [("8:12", "8:22"), ("18:34", "18:39")])


# --- Missing data. At 10:00, the room quickly becomes very humid. At 15:00, it is dry again ---


def humid_from_10_to_15(noise):
    return simulate(noise, 50, ("10:00", "15:00", 80, 0.5), ("15:00", "16:00", 50, 0.5))


NORMAL = [("10:15", "10:18"), ("15:31", "15:33")]


def test_nothing_is_missing(noise):
    expect(tickets_of(humid_from_10_to_15(noise)), NORMAL)


def test_a_sensor_that_is_silent_for_5_minutes_changes_little(noise):
    day = humid_from_10_to_15(noise)
    expect(tickets_of(day, ("10:05", "10:10")), [("10:15", "10:21"), NORMAL[1]])
    expect(tickets_of(day, ("15:10", "15:15")), NORMAL)


@pytest.mark.parametrize(("back", "opened"), [("10:20", "10:41"), ("11:05", "11:26")])
def test_after_15_or_60_silent_minutes_the_ticket_waits_for_enough_readings(noise, back, opened):
    """21 minutes, because less than 10 of the 30 minutes may be without a reading."""
    found = tickets_of(humid_from_10_to_15(noise), ("10:05", back))
    expect(found, [(opened, opened), NORMAL[1]])


@pytest.mark.parametrize(("back", "closed"), [("15:25", "15:55"), ("16:10", "16:40")])
def test_after_15_or_60_silent_minutes_the_closing_starts_again(noise, back, closed):
    found = tickets_of(humid_from_10_to_15(noise), ("15:10", back))
    expect(found, [NORMAL[0], (closed, closed)])


@pytest.mark.parametrize("back", ["12:05", "12:15", "13:00"])
def test_a_silent_sensor_keeps_its_ticket(noise, back):
    expect(tickets_of(humid_from_10_to_15(noise), ("12:00", back)), NORMAL)


def test_a_reading_every_third_minute_is_not_enough_for_a_ticket(noise):
    assert tickets_of(humid_from_10_to_15(noise), every=3) == []


def test_a_reading_every_second_minute_is_enough(noise):
    expect(
        tickets_of(humid_from_10_to_15(noise), every=2), [("10:14", "10:20"), ("15:30", "15:34")]
    )
