"""How the collector treats data that may come from somebody else's device."""

import json
import logging
from datetime import UTC, datetime, timedelta

import pytest
from support.sensors import BATHROOM, BEDROOM, WRONG_ADDRESS

from home_control_room.collectors.govee.collector import Collector
from home_control_room.collectors.govee.simulator import encode, send

REAL = encode(20.5, 50.0, 100)
FALSE = encode(20.5, 95.0, 100)
OTHER_NAME = (
    "bedroom: another device uses the name of this sensor. Its data is ignored. If the real "
    "readings are missing, check the address in the config file"
)
JUMP = "bedroom: ignoring readings that jump too far. They may be false"


class Harness:
    def __init__(self):
        self.elapsed = 0.0
        self.lines = []
        self.rejections = []
        self.server_is_there = True
        self.collector = Collector(
            [BEDROOM, BATHROOM],
            output=lambda line: self.lines.append(json.loads(line)),
            send_rejection=self.send_rejection,
            monotonic=lambda: self.elapsed,
            utc_now=lambda: datetime(2030, 1, 1, tzinfo=UTC) + timedelta(seconds=self.elapsed),
        )

    def send_rejection(self, line):
        if self.server_is_there:
            self.rejections.append(json.loads(line))
        return self.server_is_there

    def real(self, payload=REAL):
        send(self.collector, BEDROOM.name_ending, BEDROOM.address, payload, -60)

    def stranger(self, address=WRONG_ADDRESS):
        send(self.collector, BEDROOM.name_ending, address, FALSE, -40)

    def advance(self, seconds, *actions):
        for _ in range(seconds):
            self.elapsed += 1
            for action in actions:
                action()
            # Always active, so that its silence does not appear in the log.
            send(self.collector, BATHROOM.name_ending, BATHROOM.address, REAL, -60)
            self.collector.tick()

    def humidities(self):
        return [line["humidity"] for line in self.lines if line["room"] == "bedroom"]


@pytest.fixture
def harness(caplog):
    caplog.set_level(logging.INFO)
    return Harness()


def false(harness):
    return lambda: harness.real(FALSE)


def test_real_sensor_works_while_another_device_uses_its_name(harness, caplog):
    harness.advance(3600, harness.stranger, harness.real, harness.stranger)
    assert harness.humidities() == [50.0] * 60
    assert caplog.messages == [OTHER_NAME]


def test_other_device_is_no_sign_of_life(harness, caplog):
    harness.advance(10, harness.real)
    harness.advance(3600, harness.stranger)
    assert harness.humidities() == [50.0]
    assert caplog.messages == [OTHER_NAME, "bedroom: sensor has been silent for 10 minutes"]


def test_other_device_with_broken_data_is_no_fault(harness, caplog):
    def broken():
        send(harness.collector, BEDROOM.name_ending, WRONG_ADDRESS, b"broken", -60)

    harness.advance(60, harness.real, broken)
    assert caplog.messages == [OTHER_NAME]


def test_address_of_another_configured_sensor_is_wrong_too(harness, caplog):
    harness.advance(1, lambda: harness.stranger(BATHROOM.address))
    assert caplog.messages == [OTHER_NAME]


def test_address_is_compared_without_capital_letters(harness, caplog):
    lower = BEDROOM.address.lower()
    assert lower != BEDROOM.address
    assert harness.collector.identify(BEDROOM.name_ending, lower) == "bedroom"
    assert caplog.messages == []


def test_warning_comes_again_after_10_quiet_minutes(harness, caplog):
    harness.advance(1, harness.real, harness.stranger)
    harness.advance(599, harness.real)
    harness.stranger()
    assert caplog.messages == [OTHER_NAME]
    harness.advance(600, harness.real)
    harness.stranger()
    assert caplog.messages == [OTHER_NAME] * 2


def test_jump_is_not_printed_but_a_sign_of_life(harness, caplog):
    harness.advance(120, harness.real)
    harness.advance(599, false(harness))
    assert harness.humidities() == [50.0] * 2
    assert caplog.messages == [JUMP]


def test_real_and_false_data_from_the_same_address(harness, caplog):
    harness.advance(120, harness.real)
    harness.advance(3600, harness.real, false(harness))
    assert harness.humidities() == [50.0] * 62
    assert caplog.messages == [JUMP]


@pytest.mark.parametrize("real_first", [True, False])
@pytest.mark.parametrize("seconds_before", [90, 119, 120])  # a report comes every 60 seconds
def test_two_false_steps_do_not_replace_the_real_readings(
    harness, caplog, seconds_before, real_first
):
    harness.advance(seconds_before, harness.real)
    for humidity in (70.0, 90.0):  # within one second
        harness.elapsed += 0.5
        harness.real(encode(20.5, humidity, 100))
        harness.collector.tick()
    both = [harness.real, false(harness)]
    harness.advance(3600, *(both if real_first else reversed(both)))
    assert len(harness.humidities()) >= 60
    assert set(harness.humidities()[2:]) == {50.0}
    assert max(harness.humidities()) <= 70.0
    assert caplog.messages == [JUMP]


@pytest.mark.parametrize("real_first", [True, False])
def test_false_series_in_small_steps_does_not_win(harness, real_first):
    harness.advance(120, harness.real)
    steps = (min(50.0 + number, 99.0) for number in range(10_000))
    both = [harness.real, lambda: harness.real(encode(20.5, next(steps), 100))]
    harness.advance(3600, *(both if real_first else reversed(both)))
    assert all(humidity <= 71.0 for humidity in harness.humidities())
    assert len(harness.humidities()) <= 3  # then nobody can know which readings are real
    harness.lines.clear()
    harness.advance(720, harness.real)
    assert set(harness.humidities()) == {50.0}


def test_changed_values_that_stay_are_accepted_and_logged(harness, caplog):
    harness.advance(120, harness.real)
    harness.advance(720, false(harness))
    assert harness.humidities() == [50.0] * 2 + [95.0] * 2
    assert caplog.messages == [
        JUMP,
        "bedroom: the changed values stayed for 10 minutes. They are accepted now",
    ]


def test_contradiction_right_after_the_start_prints_neither(harness, caplog):
    harness.advance(30, false(harness))
    harness.advance(3600, harness.real, false(harness))
    assert harness.humidities() == []  # also not the value from before the contradiction
    harness.advance(720, harness.real)
    assert set(harness.humidities()) == {50.0}
    assert caplog.messages[0] == JUMP


def test_flood_with_many_addresses(harness, caplog):
    numbers = iter(range(10_000))

    def flood():
        for _ in range(100):
            harness.stranger(f"invented-address-{next(numbers)}")

    harness.advance(100, harness.real, flood)
    assert next(numbers, None) is None
    assert harness.humidities() == [50.0]
    assert caplog.messages == [OTHER_NAME]
    assert len(harness.rejections) == 2


def test_server_learns_about_rejections_once_a_minute(harness):
    harness.advance(120, harness.real)
    assert harness.rejections == []
    harness.advance(1, harness.real, harness.stranger)
    assert harness.rejections == [
        {"time": "2030-01-01T00:02:01Z", "room": "bedroom", "reason": "address"}
    ]
    harness.advance(59, harness.real, harness.stranger, false(harness))
    assert len(harness.rejections) == 1
    harness.advance(1, harness.real, false(harness))
    assert harness.rejections[1:] == [
        {"time": "2030-01-01T00:03:01Z", "room": "bedroom", "reason": "jump"}
    ]


def test_last_rejection_is_not_forgotten(harness):
    """Its time counts for the status, and it can come soon after the one before."""
    harness.advance(120, harness.real)
    harness.advance(30, harness.real, harness.stranger)
    harness.advance(600, harness.real)
    assert [message["time"] for message in harness.rejections] == [
        "2030-01-01T00:02:01Z",
        "2030-01-01T00:02:30Z",
    ]


def test_only_the_latest_rejection_waits_for_the_server(harness):
    harness.server_is_there = False
    harness.advance(3600, harness.real, harness.stranger)
    harness.server_is_there = True
    harness.advance(120, harness.real)
    assert [message["time"] for message in harness.rejections] == ["2030-01-01T01:00:00Z"]
