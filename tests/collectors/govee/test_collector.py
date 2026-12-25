import itertools
import json
import logging
from datetime import UTC, datetime, timedelta

import pytest

from home_control_room.collectors.govee.collector import Collector

BEDROOM = "GVH5075_AB12"
BATHROOM = "GVH5075_EF56"
VALID = bytes.fromhex("0003215D6400")
SENSOR_ERROR = bytes.fromhex("0003215DE400")


class Harness:
    """A collector with a fake clock that records its output."""

    def __init__(self, sensors):
        self.elapsed = 0.0
        self.lines = []
        self.collector = Collector(
            sensors,
            output=lambda line: self.lines.append(json.loads(line)),
            monotonic=lambda: self.elapsed,
            utc_now=lambda: datetime(2030, 1, 1, tzinfo=UTC) + timedelta(seconds=self.elapsed),
        )

    def advance(self, seconds, *, sending=(), payload=VALID):
        """Let time pass in steps of one second. The given sensors keep advertising."""
        for _ in range(seconds):
            self.elapsed += 1
            for name in sending:
                self.collector.handle(name, payload, -60)
            self.collector.tick()


@pytest.fixture
def harness(caplog):
    caplog.set_level(logging.INFO)
    return Harness({BEDROOM: "bedroom"})


def test_line_contains_all_fields(harness):
    harness.advance(58)
    harness.collector.handle(BEDROOM, VALID, -61)
    harness.advance(2)
    assert harness.lines == [
        {
            "time": "2030-01-01T00:00:58Z",
            "room": "bedroom",
            "temperature": 20.5,
            "humidity": 14.9,
            "battery": 100,
            "rssi": -61,
        }
    ]


def test_first_line_comes_after_60_seconds(harness):
    harness.advance(59, sending=[BEDROOM])
    assert harness.lines == []
    harness.advance(1, sending=[BEDROOM])
    assert len(harness.lines) == 1


def test_stable_values_still_print_a_line_every_60_seconds(harness, caplog):
    # Identical advertisements for 20 minutes: longer than the silence limit.
    harness.advance(20 * 60, sending=[BEDROOM])

    assert len(harness.lines) == 20
    assert len({(line["temperature"], line["humidity"]) for line in harness.lines}) == 1
    times = [datetime.fromisoformat(line["time"]) for line in harness.lines]
    assert {later - earlier for earlier, later in itertools.pairwise(times)} == {
        timedelta(seconds=60)
    }
    assert caplog.messages == []


def test_no_line_without_a_new_advertisement(harness):
    harness.advance(60, sending=[BEDROOM])
    harness.advance(120)
    assert len(harness.lines) == 1


def test_one_line_per_sensor_with_the_latest_values():
    harness = Harness({BEDROOM: "bedroom", BATHROOM: "bathroom"})
    harness.collector.handle(BEDROOM, bytes.fromhex("0080D0EC4B00"), -50)
    harness.advance(60, sending=[BEDROOM, BATHROOM])
    assert [(line["room"], line["temperature"]) for line in harness.lines] == [
        ("bedroom", 20.5),
        ("bathroom", 20.5),
    ]


def test_rhythm_recovers_after_a_long_pause(harness):
    harness.elapsed = 200  # for example, the process was suspended
    harness.advance(1, sending=[BEDROOM])
    assert len(harness.lines) == 1
    harness.advance(38, sending=[BEDROOM])
    assert len(harness.lines) == 1
    harness.advance(1, sending=[BEDROOM])  # second 240
    assert len(harness.lines) == 2


def test_sensor_is_matched_by_the_end_of_its_name():
    harness = Harness({"AB12": "bedroom"})
    harness.advance(60, sending=[BEDROOM])
    assert [line["room"] for line in harness.lines] == ["bedroom"]


def test_unknown_sensor_is_ignored_and_not_logged(harness, caplog):
    harness.advance(60, sending=["GVH5075_AB12_X", "GVH5075_9999"])
    assert harness.lines == []
    assert caplog.messages == []


def test_silent_sensor_warns_once_and_logs_the_return(harness, caplog):
    harness.advance(30, sending=[BEDROOM])
    harness.advance(599)
    assert caplog.messages == []
    harness.advance(1)
    assert caplog.messages == ["bedroom: sensor has been silent for 10 minutes"]
    assert caplog.records[0].levelno == logging.WARNING

    harness.advance(3600)
    assert len(caplog.messages) == 1

    harness.advance(5, sending=[BEDROOM])
    assert caplog.messages[1:] == ["bedroom: sensor is back"]


def test_each_silent_period_warns_again(harness, caplog):
    for _ in range(2):
        harness.advance(1, sending=[BEDROOM])
        harness.advance(700)
    assert caplog.messages == [
        "bedroom: sensor has been silent for 10 minutes",
        "bedroom: sensor is back",
        "bedroom: sensor has been silent for 10 minutes",
    ]


def test_sensor_never_seen_warns_once_and_logs_the_first_contact(harness, caplog):
    harness.advance(599)
    assert caplog.messages == []
    harness.advance(1)
    assert caplog.messages == ["bedroom: sensor has not been seen since the start 10 minutes ago"]
    assert caplog.records[0].levelno == logging.WARNING
    harness.advance(3600)
    assert len(caplog.messages) == 1

    harness.advance(60, sending=[BEDROOM])
    assert caplog.messages[1:] == ["bedroom: sensor is back"]
    assert len(harness.lines) == 1


def test_only_the_silent_sensor_warns(caplog):
    harness = Harness({BEDROOM: "bedroom", BATHROOM: "bathroom"})
    harness.advance(600, sending=[BEDROOM])
    assert caplog.messages == ["bathroom: sensor has not been seen since the start 10 minutes ago"]


def test_invalid_data_warns_once_and_is_not_silence(harness, caplog):
    harness.advance(700, sending=[BEDROOM], payload=SENSOR_ERROR)
    assert harness.lines == []
    assert caplog.messages == ["bedroom: ignoring invalid sensor data: the sensor reports an error"]
    harness.advance(60, sending=[BEDROOM])
    assert caplog.messages[1:] == ["bedroom: sensor data is valid again"]
    assert len(harness.lines) == 1
