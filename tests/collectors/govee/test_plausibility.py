import math

import pytest

from home_control_room.collectors.govee.decoder import Reading
from home_control_room.collectors.govee.plausibility import PlausibilityCheck, Verdict

ACCEPTED, NEW_STATE = Verdict.ACCEPTED, Verdict.NEW_STATE
REJECTED, DISPUTED = Verdict.REJECTED, Verdict.DISPUTED

HOUR = 3600


class Sensor:
    """Sends readings to a check. The test decides how fast the time passes."""

    def __init__(self):
        self.now = 1000.0
        self.checks = PlausibilityCheck()

    def send(self, temperature=20.0, humidity=50.0, *, after=2.0):
        self.now += after
        return self.checks.check(Reading(temperature, humidity, 100), self.now)

    def repeat(self, seconds, *values, every=2.0):
        """Send the same values for a time and return all different verdicts."""
        return {self.send(*values, after=every) for _ in range(int(seconds / every))}


@pytest.fixture
def known():
    """A sensor that has sent 20 °C and 50 % for an hour."""
    sensor = Sensor()
    assert sensor.repeat(HOUR) == {ACCEPTED}
    return sensor


# --- What happens in a home must be accepted ---


def approach(start, end, minutes):
    """A sensor follows a sudden change slowly. After the given time, 63 % are done."""
    return lambda seconds: end + (start - end) * math.exp(-seconds / 60 / minutes)


@pytest.mark.parametrize("received_every", [2, 10, 20])
@pytest.mark.parametrize(
    ("temperature", "humidity", "refresh"),
    [
        # The maker says that the sensor refreshes its values every 2 seconds. One minute is
        # the slowest that we expect. Then a jump contains the change of a whole minute.
        pytest.param(approach(22, 27, 5), approach(50, 95, 3), 2, id="shower"),
        pytest.param(approach(22, 27, 5), approach(50, 95, 3), 60, id="shower, slow refresh"),
        pytest.param(approach(21, 0, 4), approach(50, 25, 2), 2, id="window in winter"),
        pytest.param(approach(21, 0, 4), approach(50, 25, 2), 60, id="window, slow refresh"),
        pytest.param(approach(27, 22, 5), approach(95, 50, 3), 60, id="after a shower"),
        pytest.param(approach(24, -8, 8), approach(90, 20, 4), 60, id="balcony, slow sensor"),
    ],
)
def test_normal_changes_are_accepted(temperature, humidity, refresh, received_every):
    sensor = Sensor()
    start = temperature(0), humidity(0)
    assert sensor.repeat(300, *start) == {ACCEPTED}
    for seconds in range(0, HOUR, received_every):
        measured_at = seconds // refresh * refresh
        values = round(temperature(measured_at), 1), round(humidity(measured_at), 1)
        assert sensor.send(*values, after=received_every) is ACCEPTED, (seconds, values)


@pytest.mark.parametrize("refresh", [2, 60])
@pytest.mark.parametrize(
    ("temperature", "humidity"),
    [
        pytest.param(approach(24, -8, 4), approach(90, 20, 1), id="bathroom to balcony"),
        pytest.param(approach(-8, 24, 4), approach(85, 40, 1), id="balcony to room"),
    ],
)
def test_moving_a_sensor_far_pauses_it_for_a_short_time(temperature, humidity, refresh):
    """The price for limits that stop an imitator."""
    sensor = Sensor()
    sensor.repeat(300, temperature(0), humidity(0))
    rejected = []
    for seconds in range(0, HOUR, 2):
        measured_at = seconds // refresh * refresh
        values = round(temperature(measured_at), 1), round(humidity(measured_at), 1)
        if sensor.send(*values) in (REJECTED, DISPUTED):
            rejected.append(seconds)
    assert rejected
    assert rejected[-1] < 12 * 60


def test_change_during_a_pause_is_accepted(known):
    """For example a new battery, or no reception while somebody has a shower."""
    assert known.send(26.0, 80.0, after=3 * 60) is ACCEPTED


# --- Limits ---


@pytest.mark.parametrize(
    ("temperature", "humidity", "after", "verdict"),
    [
        (28.0, 70.0, 0, ACCEPTED),
        (12.0, 30.0, 0, ACCEPTED),
        (28.1, 50.0, 0, REJECTED),
        (11.9, 50.0, 0, REJECTED),
        (20.0, 70.1, 0, REJECTED),
        (20.0, 29.9, 0, REJECTED),
        # 3 °C and 10 % more for each minute without data.
        (34.0, 90.0, 120, ACCEPTED),
        (34.1, 50.0, 120, REJECTED),
        (20.0, 90.1, 120, REJECTED),
    ],
)
def test_limits(known, temperature, humidity, after, verdict):
    assert known.send(temperature, humidity, after=after) is verdict


def test_numbers_that_a_computer_cannot_store_exactly():
    sensor = Sensor()
    sensor.repeat(HOUR, 8.1, 12.2)
    assert 16.1 - 8.1 > 8  # the reason for this test
    assert 32.2 - 12.2 > 20
    assert sensor.send(16.1, 32.2, after=0) is ACCEPTED


@pytest.mark.parametrize("step", [0.1, 0.5, 1, 5])
@pytest.mark.parametrize(
    ("temperature", "humidity"), [(0.4, 0), (-0.4, 0), (0, 1), (0, -1)], ids=str
)
def test_small_steps_get_no_further_than_a_large_one(known, step, temperature, humidity):
    """The limit counts from every reading, not only from the last one."""
    changes = [0]
    for number in range(1, 200):  # within 2 seconds
        change = round(number * step, 1)
        values = 20 + temperature * change, 50 + humidity * change
        if known.send(*values, after=0.01) is ACCEPTED:
            changes.append(change)
    assert 20 - step <= max(changes) <= 20.4  # 20 % or 8 °C


@pytest.mark.parametrize(
    ("extreme", "opposite"),
    [
        ((28.0, 50.0), (19.9, 50.0)),
        ((12.0, 50.0), (20.1, 50.0)),
        ((20.0, 70.0), (20.0, 49.9)),
        ((20.0, 30.0), (20.0, 50.1)),
    ],
)
def test_short_extreme_value_still_counts(known, extreme, opposite):
    """Also if other readings came right after it."""
    assert known.send(after=11) is ACCEPTED
    assert known.send(*extreme, after=0.1) is ACCEPTED
    assert known.send(after=0.1) is ACCEPTED
    assert known.send(*opposite, after=0.1) is DISPUTED


def test_two_steps_within_a_second_do_not_replace_the_real_values(known):
    assert known.send(20.0, 70.0, after=0.5) is ACCEPTED
    assert known.send(20.0, 90.0, after=0.5) is REJECTED
    for _ in range(HOUR):
        assert known.send(after=0.5) is ACCEPTED
        assert known.send(20.0, 90.0, after=0.5) is REJECTED


@pytest.mark.parametrize(("per_minute", "accepted"), [(10, True), (20, False)])
def test_changes_add_up_over_the_whole_time(known, per_minute, accepted):
    verdicts = {known.send(20.0, 50 + per_minute * second / 60, after=1) for second in range(150)}
    assert (verdicts == {ACCEPTED}) is accepted


def test_flood_needs_no_memory(known):
    """Only the extremes of each 10 seconds are kept, for 10 minutes."""
    for _ in range(10_000):
        known.send(after=0.1)
    assert len(known.checks._trusted._slots) <= 62


# --- Real and false readings at the same time ---


@pytest.mark.parametrize("real_first", [True, False])
@pytest.mark.parametrize("every", [2, 20, 60], ids=lambda every: f"real one every {every} s")
@pytest.mark.parametrize("step", [0.1, 1, 5, 20])
def test_imitator_with_small_steps_does_not_win(known, step, every, real_first):
    """It moves away from the real values as far as it can, and then stays there."""
    real = 50.0
    false = accepted = real
    for second in range(HOUR):
        for is_real in (real_first, not real_first):
            if is_real:
                if second % every == 0:
                    real = 50.0 + second // every % 2 / 10  # a normal small change
                    known.send(20.0, real, after=0.25)
                continue
            false = min(accepted + step, 99.9)
            verdict = known.send(20.0, false, after=0.25)
            assert verdict is not NEW_STATE
            if verdict is ACCEPTED:
                accepted = false
                # One step, and what the limit grows until the next real reading.
                assert accepted - real <= 20.3 + 10 * every / 60
        known.now += 0.5
    known.repeat(660)
    assert known.send() is ACCEPTED  # the real sensor is back soon after the attack


def test_real_sensor_that_returns_after_false_steps_is_noticed(known):
    """Without real readings in between, false ones can move away. But they do not stay trusted."""
    for minute in range(1, 5):
        assert known.send(20.0, 50.0 + 10 * minute, after=60) is ACCEPTED
    assert known.send() is DISPUTED
    assert known.send(20.0, 90.0) is REJECTED


def test_single_false_reading_changes_nothing(known):
    assert known.send(20.0, 95.0) is REJECTED
    assert known.repeat(60) == {ACCEPTED}


def test_alternating_readings_keep_the_plausible_ones(known):
    for _ in range(HOUR):
        assert known.send(20.0, 95.0, after=0.5) is REJECTED
        assert known.send(after=0.5) is ACCEPTED


def test_many_false_readings_for_each_real_one(known):
    """The real sensor is received only once in 9 minutes."""
    for _ in range(10):
        assert known.repeat(9 * 60, 20.0, 95.0) == {REJECTED}
        assert known.send() is ACCEPTED


def test_waiting_does_not_help_an_imitator(known):
    """The limit does not grow while false data arrives, also if the real sensor is silent."""
    assert known.repeat(9 * 60, 20.0, 80.0) == {REJECTED}


def test_different_false_readings_are_never_accepted(known):
    for number in range(HOUR):
        assert known.send(20.0, 95.0 if number % 2 else 0.0, after=1) is REJECTED
    assert known.send() is ACCEPTED  # and the real sensor can return at any time


# --- A real change that looks false ---


def test_changed_values_are_accepted_after_10_minutes(known):
    verdicts = [known.send(35.0, 95.0, after=1) for _ in range(601)]
    assert set(verdicts[:600]) == {REJECTED}
    assert verdicts[600] is NEW_STATE
    assert known.repeat(60, 35.0, 95.0) == {ACCEPTED}
    # Now the old values are the ones that jump.
    assert known.send() is REJECTED


def test_changed_values_may_keep_changing_slowly(known):
    verdicts = [known.send(35.0 - second / 60, 95.0, after=1) for second in range(601)]
    assert verdicts[-1] is NEW_STATE


def test_a_value_near_the_old_ones_starts_the_time_again(known):
    assert known.repeat(9 * 60, 35.0, 95.0) == {REJECTED}
    assert known.send() is ACCEPTED
    assert known.repeat(9 * 60, 35.0, 95.0) == {REJECTED}


def test_changed_values_with_a_long_pause_are_a_new_start(known):
    assert known.send(35.0, 95.0) is REJECTED
    assert known.send(35.0, 95.0, after=11 * 60) is ACCEPTED


# --- Start of the collector, and a sensor that was silent for long ---


@pytest.fixture(params=["start", "after a long silence"])
def unknown(request, known):
    if request.param == "start":
        return Sensor()
    known.now += 600 - 2
    return known


def test_first_reading_is_accepted(unknown):
    assert unknown.send(-15.0, 99.0) is ACCEPTED


@pytest.mark.parametrize("first_is_false", [True, False])
def test_contradiction_at_the_start_trusts_nobody(unknown, first_is_false):
    """Nobody can know who is real. So there are no readings until one of them has stopped."""
    real, false = (20.0, 50.0), (20.0, 95.0)
    first, second = (false, real) if first_is_false else (real, false)
    assert unknown.send(*first) is ACCEPTED
    assert unknown.send(*second) is DISPUTED
    for _ in range(HOUR // 2):
        assert unknown.send(*first, after=1) is REJECTED
        assert unknown.send(*second, after=1) is REJECTED
    assert unknown.repeat(590, *real) == {REJECTED}
    assert NEW_STATE in unknown.repeat(20, *real)


def test_silence_after_a_contradiction_is_a_new_start():
    sensor = Sensor()
    assert sensor.send() is ACCEPTED
    assert sensor.send(20.0, 95.0) is DISPUTED
    assert sensor.send(after=600) is ACCEPTED
    assert sensor.repeat(HOUR) == {ACCEPTED}


def test_sensor_is_trusted_after_a_minute(unknown):
    assert unknown.repeat(62) == {ACCEPTED}
    assert unknown.send(20.0, 95.0) is REJECTED
    assert unknown.send() is ACCEPTED
