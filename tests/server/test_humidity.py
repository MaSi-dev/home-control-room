"""The rules of "When tickets open and close" in docs/api.md, without a database."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from home_control_room.server.humidity import Limits, evaluate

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


def check(*parts, limits=LIMITS, is_open=False, checked_until=None, only_after=None):
    """Return (opened at minute, closed at minute, highest humidity) of each episode."""

    def minute(time):
        return None if time is None else (time - START) / timedelta(minutes=1)

    found = evaluate(
        readings(*parts) if isinstance(parts[0][0], int) else parts,
        limits,
        is_open=is_open,
        checked_until=None if checked_until is None else at(checked_until),
        only_after=None if only_after is None else at(only_after),
    )
    return [(minute(e.opened_at), minute(e.closed_at), float(e.highest)) for e in found]


# --- Open ---


def test_opens_after_exactly_30_minutes_above_the_limit():
    assert check((0, 29, 65.1)) == []
    assert check((0, 30, 65.1)) == [(30, None, 65.1)]


def test_exactly_the_limit_is_not_above_it():
    assert check((0, 200, 65.0)) == []


def test_one_reading_at_the_limit_starts_the_series_again():
    assert check((0, 20, 70), (21, 21, 65.0), (22, 51, 70)) == []
    assert check((0, 20, 70), (21, 21, 65.0), (22, 52, 70)) == [(52, None, 70)]


def test_the_series_and_not_the_number_of_readings_counts():
    dense = [(at(second / 60), Decimal(70)) for second in range(29 * 60 + 60)]
    assert check(*dense) == []  # 29:59
    sparse = [(at(minute), Decimal(70)) for minute in (0, 9, 18, 27, 30)]
    assert check(*sparse) == [(30, None, 70)]


def test_a_gap_of_10_minutes_ends_the_series():
    almost = timedelta(minutes=9, seconds=59, milliseconds=999)
    first = readings((0, 20, 70))
    second = first[-1][0] + almost
    assert check(*first, (second, Decimal(70)), (at(30), Decimal(70))) == [(30, None, 70)]
    assert check((0, 20, 70), (30, 59, 70)) == []
    assert check((0, 20, 70), (30, 60, 70)) == [(60, None, 70)]


def test_a_silent_sensor_opens_nothing():
    assert check((0, 25, 70)) == []
    assert check((0, 25, 70), (100, 120, 70)) == []


def test_only_one_ticket_is_open_at_a_time():
    assert check((0, 200, 70)) == [(30, None, 70)]
    assert check((0, 200, 70), is_open=True) == [(None, None, 70)]


# --- Close ---


def test_closes_after_exactly_30_minutes_below_the_limit():
    assert check((0, 29, 59.9), is_open=True) == [(None, None, 59.9)]
    assert check((0, 30, 59.9), is_open=True) == [(None, 30, 59.9)]


def test_exactly_the_lower_limit_is_not_below_it():
    assert check((0, 200, 60.0), is_open=True) == [(None, None, 60)]


def test_between_the_limits_nothing_changes_but_the_series_ends():
    assert check((0, 300, 62)) == []
    assert check((0, 300, 62), is_open=True) == [(None, None, 62)]
    assert check((0, 25, 55), (26, 26, 62), (27, 56, 55), is_open=True) == [(None, None, 62)]
    assert check((0, 25, 55), (26, 26, 62), (27, 57, 55), is_open=True) == [(None, 57, 62)]
    assert check((0, 25, 70), (26, 26, 62), (27, 56, 70)) == []


def test_a_silent_sensor_closes_nothing():
    assert check((0, 20, 50), (30, 59, 50), is_open=True) == [(None, None, 50)]
    assert check((0, 20, 50), (30, 60, 50), is_open=True) == [(None, 60, 50)]


def test_without_an_open_ticket_nothing_closes():
    assert check((0, 300, 40)) == []


# --- After an interruption ---


def test_a_backlog_with_a_complete_episode_gives_a_closed_ticket():
    parts = [(0, 40, 70), (41, 45, 80.5), (46, 100, 50), (101, 131, 66)]
    assert check(*parts) == [(30, 76, 80.5), (131, None, 66)]


@pytest.mark.parametrize("step", [1, 7, 30, 45, 1000])
def test_the_result_does_not_depend_on_when_the_check_runs(step):
    all_readings = readings(
        (0, 40, 70), (41, 43, 90), (44, 80, 50), (81, 85, 62), (95, 140, 66.5), (141, 200, 59)
    )
    found, is_open, highest, checked_until = [], False, 0, None
    for end in range(0, 201 + step, step):
        known = [one for one in all_readings if one[0] < at(end)]
        for opened, closed, high in (
            check(*known, is_open=is_open, checked_until=checked_until) if known else []
        ):
            if opened is not None:
                found.append(["opened", opened])
                highest = 0
            highest = max(highest, high)
            is_open = closed is None
            if closed is not None:
                found.append(["closed", closed, highest])
        if known:
            checked_until = (known[-1][0] - START) / timedelta(minutes=1)
    assert found == [
        ["opened", 30], ["closed", 74, 90], ["opened", 125], ["closed", 171, 66.5]
    ]  # fmt: skip


def test_checked_readings_are_only_the_beginning_of_a_series():
    # Without the limit of time, this would open a ticket at minute 30 that nobody needs any more.
    assert check((0, 40, 70), (41, 50, 50), checked_until=40) == []
    assert check((0, 40, 70), checked_until=40) == []
    assert check((0, 40, 70), checked_until=29) == [(30, None, 70)]
    assert check((0, 40, 70), checked_until=35) == [(36, None, 70)]  # after changed limits


# --- Closed by a person ---


def test_after_a_person_only_later_readings_count():
    assert check((0, 70, 70), checked_until=40, only_after=40) == []
    # The series starts with the first reading after minute 40.
    assert check((0, 71, 70), checked_until=40, only_after=40) == [(71, None, 70)]
    assert check((0, 71, 70), only_after=40.5) == [(71, None, 70)]


# --- Limits ---


def test_every_room_has_its_own_limits():
    limits = Limits(Decimal("50.5"), Decimal("40.5"), 5)
    assert check((0, 5, 50.5), limits=limits) == []
    assert check((0, 4, 50.6), limits=limits) == []
    assert check((0, 5, 50.6), limits=limits) == [(5, None, 50.6)]
    assert check((0, 5, 40.5), limits=limits, is_open=True) == [(None, None, 40.5)]
    assert check((0, 5, 40.4), limits=limits, is_open=True) == [(None, 5, 40.4)]


def test_changed_limits_also_count_for_older_readings():
    assert check((0, 60, 62), checked_until=59) == []
    lower = Limits(Decimal(61), Decimal(55), 30)
    assert check((0, 60, 62), limits=lower, checked_until=59) == [(60, None, 62)]
    higher = Limits(Decimal(90), Decimal(80), 30)
    assert check((0, 60, 70), limits=higher, checked_until=59, is_open=True) == [(None, 60, 70)]


def test_the_highest_humidity_belongs_to_the_series_of_the_ticket():
    # Not the 95 % before the series, and not the 80 % after the closing.
    parts = [(0, 5, 95), (6, 6, 62), (7, 20, 70), (21, 21, 77.7), (22, 40, 68)]
    assert check(*parts) == [(37, None, 77.7)]
    assert check(*parts, (41, 71, 50), (72, 75, 80)) == [(37, 71, 77.7)]
    assert check((0, 5, 70), (6, 6, 71.5), (7, 9, 66), is_open=True) == [(None, None, 71.5)]


def test_no_readings():
    assert evaluate([], LIMITS, is_open=False) == []
    assert evaluate([], LIMITS, is_open=True) == []
