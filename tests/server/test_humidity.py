"""The rules of "When tickets open and close" in docs/api.md, without a database."""

import random
import time as clock
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from support.naive_tickets import expected_tickets, random_readings

from home_control_room.server.humidity import Limits, Opening, evaluate

START = datetime(2030, 1, 1, 12, tzinfo=UTC)
LIMITS = Limits(Decimal(65), Decimal(60), 30)


def at(minute):
    return START + timedelta(minutes=minute)


def readings(*parts):
    """Each part is (first minute, last minute, humidity): one reading per minute."""
    return [
        (at(minute), Decimal(str(humidity)))
        for first, last, humidity in parts
        for minute in range(first, last + 1)
    ]


def check(*parts, limits=LIMITS, is_open=False, **times):
    """Return (opened at minute, closed at minute, highest humidity) of each ticket.

    For a ticket that was already open, only return (closed at minute,).
    """
    some = readings(*parts) if isinstance(parts[0][0], int) else parts
    times = {name: None if time is None else at(time) for name, time in times.items()}
    found = []
    for event in evaluate(some, limits, is_open=is_open, **times):
        minute = (event.time - START) / timedelta(minutes=1)
        if isinstance(event, Opening):
            found.append((minute, None, highest(some, event.counts_from, None)))
            assert float(event.highest) == highest(some, event.counts_from, event.time)
            counts_from = event.counts_from
        elif found:
            found[-1] = (found[-1][0], minute, highest(some, counts_from, event.time))
        else:
            found.append((minute,))
    return found


def highest(some, first, last):
    # Not a Decimal, so that a test can compare it with a simple number.
    values = [value for time, value in some if time >= first and (last is None or time <= last)]
    return float(max(values))


# --- Open: the average ---


def test_opens_when_the_average_of_30_minutes_is_above_the_limit():
    # 10 readings with 75 and 20 with 60 are exactly 65, which is not above.
    assert check((0, 59, 60), (60, 69, 75)) == []
    assert check((0, 59, 60), (60, 70, 75)) == [(70, None, 75)]


def test_one_reading_below_the_limit_does_not_prevent_a_ticket():
    parts = [(0, 59, 60), (60, 65, 75), (66, 66, 60), (67, 71, 75)]
    assert check(*parts[:-1], (67, 70, 75)) == []
    assert check(*parts) == [(71, None, 75)]


def test_only_the_average_counts_and_not_the_newest_reading():
    # The newest reading is far below both limits.
    assert check((0, 40, 50), (41, 58, 74), (59, 59, 53), checked_until=58) == []
    assert check((0, 40, 50), (41, 59, 74), (60, 60, 53), checked_until=59) == [(60, None, 74)]


def test_exactly_the_limit_is_not_above_it():
    assert check((0, 200, 65.0)) == []
    assert check((0, 200, 65.1)) == [(21, None, 65.1)]


@pytest.mark.parametrize("limit", ["50.1", "64.3", "65.7", "90.9"])
def test_decimal_places_make_no_errors(limit):
    """With normal floating point numbers, some of these averages would be above the limit."""
    limits = Limits(Decimal(limit), Decimal(30), 30)
    # 5 readings a bit above the limit, 5 a bit below, and so on. Each average is the limit.
    around = [
        (at(minute), limits.open_above + Decimal("0.1") * (1 if minute // 5 % 2 else -1))
        for minute in range(300)
    ]
    assert check(*around, limits=limits, checked_until=30) == []
    above = limits.open_above + Decimal("0.2")
    found = check(*around, (at(300), above), limits=limits, checked_until=30)
    assert found == [(300, None, float(above))]


def test_a_reading_that_is_exactly_30_minutes_old_does_not_count_any_more():
    # With the 100 %, the average is 65.2. Without it, 64.
    before = readings((-60, -1, 50), (0, 0, 100), (1, 29, 64))
    assert check(*before, (at(30), Decimal(64)), checked_until=29) == []
    almost = at(30) - timedelta(microseconds=1)
    ((opened, _, highest),) = check(*before, (almost, Decimal(64)), checked_until=29)
    assert (opened, highest) == (pytest.approx(30), 100)


# --- Open: enough readings ---


def test_a_sensor_needs_more_than_20_minutes_after_a_silence():
    # Less than 10 of the 30 minutes may be without a reading, also at their beginning.
    assert check((0, 20, 90)) == []
    assert check((0, 21, 90)) == [(21, None, 90)]
    exactly = [*readings((0, 19, 90)), (at(20), Decimal(90))]
    assert check(*exactly) == []
    assert len(check(*exactly, (at(20) + timedelta(microseconds=1), Decimal(90)))) == 1


def test_a_gap_of_10_minutes_prevents_a_ticket():
    before = readings((0, 60, 50), (61, 70, 60))
    after = readings((80, 85, 99))
    # The average is above the limit, but there is a gap from 70 to 80.
    assert check(*before, *after) == []
    shorter = [(at(79.999), Decimal(99)), *after]
    assert len(check(*before, *shorter)) == 1


def test_after_a_gap_only_later_readings_count():
    assert check((0, 20, 90), (30, 50, 90)) == []
    assert check((0, 20, 90), (30, 51, 90)) == [(51, None, 90)]


def test_half_of_the_minutes_need_a_reading():
    def every(step):
        return [(at(minute), Decimal(70)) for minute in range(0, 300, step)]

    assert check(*every(3)) == []
    assert check(*every(2)) == [(28, None, 70)]


def test_many_readings_in_one_minute_are_only_one_minute():
    def in_minutes(count):
        """One reading per second, but only in some minutes of each half hour."""
        return [
            (at(start + 2 * number + second / 60), Decimal(70))
            for start in range(0, 300, 30)
            for number in range(count)
            for second in range(60)
        ]

    assert check(*in_minutes(13)) == []
    assert len(check(*in_minutes(15))) == 1


def test_a_short_time_needs_half_of_its_minutes():
    limits = Limits(Decimal(65), Decimal(60), 5)
    assert check((0, 1, 70), limits=limits) == []
    assert check((0, 2, 70), limits=limits) == [(2, None, 70)]


def test_a_silent_sensor_opens_nothing():
    assert check((0, 20, 70)) == []
    assert check((0, 20, 70), (100, 120, 70)) == []


def test_only_one_ticket_is_open_at_a_time():
    assert check((0, 200, 70)) == [(21, None, 70)]
    assert check((0, 200, 70), is_open=True) == []


# --- Close ---


def test_closes_after_exactly_30_minutes_below_the_limit():
    assert check((0, 29, 59.9), is_open=True) == []
    assert check((0, 30, 59.9), is_open=True) == [(30,)]


def test_exactly_the_lower_limit_is_not_below_it():
    assert check((0, 200, 60.0), is_open=True) == []


def test_one_reading_that_is_not_below_the_limit_starts_the_closing_again():
    assert check((0, 300, 62)) == []
    assert check((0, 300, 62), is_open=True) == []
    assert check((0, 25, 55), (26, 26, 60), (27, 56, 55), is_open=True) == []
    assert check((0, 25, 55), (26, 26, 60), (27, 57, 55), is_open=True) == [(57,)]


def test_the_series_and_not_the_number_of_readings_closes():
    dense = [(at(second / 60), Decimal(50)) for second in range(29 * 60 + 60)]
    assert check(*dense, is_open=True) == []  # 29:59
    sparse = [(at(minute), Decimal(50)) for minute in (0, 9, 18, 27, 30)]
    assert check(*sparse, is_open=True) == [(30,)]


def test_a_silent_sensor_closes_nothing():
    almost = [*readings((0, 20, 50)), (at(29.999), Decimal(50)), (at(30), Decimal(50))]
    assert check(*almost, is_open=True) == [(30,)]
    assert check((0, 20, 50), (30, 59, 50), is_open=True) == []
    assert check((0, 20, 50), (30, 60, 50), is_open=True) == [(60,)]


def test_without_an_open_ticket_nothing_closes():
    assert check((0, 300, 40)) == []


def test_the_dry_series_can_begin_before_the_ticket():
    # 22 very humid minutes. The ticket opens while it is already dry again, because of the gap.
    parts = [(0, 10, 99), (11, 60, 50)]
    assert check(*parts) == [(21, 41, 99)]


# --- After an interruption ---


def test_a_backlog_with_a_complete_episode_gives_a_closed_ticket():
    parts = [(0, 40, 70), (41, 45, 80.5), (46, 100, 50), (101, 131, 66)]
    assert check(*parts) == [(21, 76, 80.5), (129, None, 66)]


def in_parts(all_readings, limits, ends):
    """Check in several steps, as after interruptions. Return the tickets as in `naive_tickets`."""
    found, checked_until = [], None
    for end in ends:
        known = all_readings[:end]
        is_open = bool(found) and found[-1][1] is None
        for event in evaluate(known, limits, is_open=is_open, checked_until=checked_until):
            if isinstance(event, Opening):
                found.append([event.time, None, event.counts_from])
            else:
                found[-1][1] = event.time
        checked_until = known[-1][0]
    return [
        (opened, closed, highest(all_readings, first, closed)) for opened, closed, first in found
    ]


@pytest.mark.parametrize("seed", range(60))
def test_the_result_is_that_of_the_simplest_program_and_does_not_depend_on_the_parts(seed):
    rng = random.Random(seed)  # noqa: S311
    limits = Limits(Decimal(65), Decimal(60), rng.choice([5, 9, 10, 11, 30, 30, 30, 45, 240]))
    some = random_readings(rng, START, rng.choice([5, 12, 24]), Decimal)
    expected, _ = expected_tickets(some, limits)
    expected = [(one.opened, one.closed, float(one.highest)) for one in expected]
    count = len(some)
    assert in_parts(some, limits, [count]) == expected
    for number in (3, 40):
        ends = sorted({rng.randrange(1, count) for _ in range(number)} | {count})
        assert in_parts(some, limits, ends) == expected
    if count < 400:
        assert in_parts(some, limits, range(1, count + 1)) == expected


def test_the_random_readings_open_and_close_tickets():
    """Otherwise, the test above would compare nothing."""
    tickets = []
    for seed in range(20):
        rng = random.Random(seed)  # noqa: S311
        some = random_readings(rng, START, 24, Decimal)
        tickets += expected_tickets(some, LIMITS)[0]
    assert sum(one.closed is not None for one in tickets) > 20


def test_checked_readings_do_not_open_a_ticket_themselves():
    # Otherwise, this would open a ticket at minute 21 that nobody needs any more.
    assert check((0, 40, 70), (41, 80, 50), checked_until=60) == []
    assert check((0, 40, 70), checked_until=40) == []
    assert check((0, 40, 70), checked_until=20) == [(21, None, 70)]
    assert check((0, 40, 70), checked_until=35) == [(36, None, 70)]  # after changed limits


def test_a_long_backlog_is_fast():
    """Each reading may only be looked at a few times, not once for each reading after it."""
    limits = Limits(Decimal(65), Decimal(60), 240)
    dense = [(START + timedelta(seconds=number / 10), Decimal(65)) for number in range(100_000)]
    begin = clock.monotonic()
    assert evaluate(dense, limits, is_open=False) == []
    assert clock.monotonic() - begin < 5  # it needs less than 0.5 s


# --- Closed by a person ---


def test_only_readings_after_a_person_count_for_the_average():
    parts = [(0, 40, 99), (41, 41, 50), (42, 80, 65.5)]  # the 50 % count until 70
    # With the 99 % from before, the average would be high enough at once.
    assert check(*parts, checked_until=40, only_after=40) == [(71, None, 65.5)]
    assert check(*parts, checked_until=40, only_after=40.5) == [(71, None, 65.5)]
    assert check(*parts, checked_until=40) == [(41, None, 99)]


def test_after_a_person_the_humidity_must_be_below_the_lower_limit_once():
    pause = {"checked_until": 40, "only_after": 40, "paused_until": 40 + 720}
    assert check((0, 300, 70), **pause) == []
    assert check((0, 100, 70), (101, 101, 60), (102, 300, 70), **pause) == []
    assert check((0, 100, 70), (101, 101, 59.9), (102, 300, 70), **pause) == [(122, None, 70)]
    assert check((0, 41, 59.9), (42, 300, 70), **pause) == [(62, None, 70)]


def test_the_average_begins_with_the_first_reading_that_ends_the_pause():
    pause = {"checked_until": 40, "only_after": 40, "paused_until": 40 + 720}
    # The 90 % from before do not count, and a second dry reading changes nothing.
    parts = [(0, 100, 90), (101, 101, 50), (102, 110, 70), (111, 111, 50), (112, 300, 70)]
    assert check(*parts, **pause) == [(122, None, 70)]
    # The same if the dry reading was already checked.
    assert check(*parts, **{**pause, "checked_until": 110}) == [(122, None, 70)]


def test_after_12_hours_a_dry_reading_does_not_start_the_average_again():
    pause = {"checked_until": 40, "only_after": 40, "paused_until": 40 + 720}
    humid = (761, 800, 90)
    assert check((0, 759, 64), (760, 760, 50), humid, **pause) == [(762, None, 90)]
    assert check((0, 758, 64), (759, 759, 50), (760, 800, 90), **pause) == [(780, None, 90)]


def test_after_12_hours_a_person_needs_a_new_ticket_anyway():
    pause = {"checked_until": 40, "only_after": 40, "paused_until": 40 + 720}
    assert check((0, 759, 70), **pause) == []
    assert check((0, 760, 70), **pause) == [(760, None, 70)]


def test_dry_readings_from_before_a_person_do_not_end_the_pause():
    pause = {"checked_until": 40, "only_after": 40, "paused_until": 40 + 720}
    assert check((0, 40, 50), (41, 300, 70), **pause) == []


# --- Reopened by a person ---


def test_only_readings_after_the_reopening_close_the_ticket():
    assert check((0, 70, 50), checked_until=40, only_after=40, is_open=True) == []
    assert check((0, 71, 50), checked_until=40, only_after=40, is_open=True) == [(71,)]


# --- Limits ---


def test_every_room_has_its_own_limits():
    limits = Limits(Decimal("50.5"), Decimal("40.5"), 5)
    assert check((0, 5, 50.5), limits=limits) == []
    assert check((0, 5, 50.6), limits=limits) == [(2, None, 50.6)]
    assert check((0, 5, 40.5), limits=limits, is_open=True) == []
    assert check((0, 4, 40.4), limits=limits, is_open=True) == []
    assert check((0, 5, 40.4), limits=limits, is_open=True) == [(5,)]


def test_changed_limits_also_count_for_older_readings():
    assert check((0, 60, 62), checked_until=59) == []
    lower = Limits(Decimal(61), Decimal(55), 30)
    assert check((0, 60, 62), limits=lower, checked_until=59) == [(60, None, 62)]
    higher = Limits(Decimal(90), Decimal(80), 30)
    assert check((0, 60, 70), limits=higher, checked_until=59, is_open=True) == [(60,)]


def test_the_highest_humidity_belongs_to_the_ticket():
    # From the 30 minutes before the opening, but not the 95 % before them or the 80 % later.
    parts = [(0, 5, 95), (6, 40, 40), (41, 41, 90), (42, 80, 68)]
    assert check(*parts) == [(67, None, 90)]
    assert check(*parts, (81, 111, 50), (112, 113, 80)) == [(67, 111, 90)]


def test_no_readings():
    assert evaluate([], LIMITS, is_open=False) == []
    assert evaluate([], LIMITS, is_open=True) == []
