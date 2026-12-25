import inspect
import itertools
import json
import logging
import time
from datetime import UTC, datetime, timedelta

import pytest
from support.sensors import BATHROOM, BEDROOM

from home_control_room.collectors.govee.collector import Collector
from home_control_room.collectors.govee.config import SensorConfig
from home_control_room.collectors.govee.simulator import send

VALID = bytes.fromhex("0003215D6400")
SENSOR_ERROR = bytes.fromhex("0003215DE400")


class Harness:
    """A collector with a fake clock that records its output."""

    def __init__(self, *sensors):
        self.elapsed = 0.0
        self.lines = []
        self.collector = Collector(
            sensors,
            output=lambda line: self.lines.append(json.loads(line)),
            monotonic=lambda: self.elapsed,
            utc_now=lambda: datetime(2030, 1, 1, tzinfo=UTC) + timedelta(seconds=self.elapsed),
        )

    def send(self, sensor, payload=VALID, rssi=-60):
        send(self.collector, sensor.name_ending, sensor.address, payload, rssi)

    def advance(self, seconds, *, sending=(), payload=VALID):
        """Let time pass in steps of one second. The given sensors keep advertising."""
        for _ in range(seconds):
            self.elapsed += 1
            for sensor in sending:
                self.send(sensor, payload)
            self.collector.tick()


@pytest.fixture
def harness(caplog):
    caplog.set_level(logging.INFO)
    return Harness(BEDROOM)


def test_line_contains_all_fields(harness):
    harness.advance(58)
    harness.send(BEDROOM, VALID, -61)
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


def test_each_room_reports_its_own_latest_values():
    harness = Harness(BEDROOM, BATHROOM)
    harness.advance(10, sending=[BEDROOM, BATHROOM])
    harness.send(BATHROOM, bytes.fromhex("00030A884B00"), -80)
    harness.advance(10)
    harness.send(BEDROOM, VALID, -50)
    harness.advance(40)
    assert harness.lines == [
        {
            "time": "2030-01-01T00:00:20Z",
            "room": "bedroom",
            "temperature": 20.5,
            "humidity": 14.9,
            "battery": 100,
            "rssi": -50,
        },
        {
            "time": "2030-01-01T00:00:10Z",
            "room": "bathroom",
            "temperature": 19.9,
            "humidity": 30.4,
            "battery": 75,
            "rssi": -80,
        },
    ]


def test_invalid_data_does_not_discard_an_earlier_valid_reading(harness):
    harness.advance(30, sending=[BEDROOM])
    harness.advance(30, sending=[BEDROOM], payload=SENSOR_ERROR)
    assert [line["time"] for line in harness.lines] == ["2030-01-01T00:00:30Z"]


def test_defaults_print_utc_time_to_stdout(capsys):
    collector = Collector([BEDROOM], report_interval=1e-9)
    before = datetime.now(UTC).replace(microsecond=0)
    collector.handle("bedroom", VALID, -60)
    after = datetime.now(UTC)
    collector.tick()

    captured = capsys.readouterr()
    assert captured.out.endswith("}\n")
    line = json.loads(captured.out)
    assert line["time"].endswith("Z")
    assert before <= datetime.fromisoformat(line["time"]) <= after


def test_default_clock_ignores_changes_of_the_wall_clock():
    assert inspect.signature(Collector).parameters["monotonic"].default is time.monotonic


def test_rhythm_recovers_after_a_long_pause(harness):
    harness.elapsed = 200  # for example, the process was suspended
    harness.advance(1, sending=[BEDROOM])
    assert len(harness.lines) == 1
    harness.advance(38, sending=[BEDROOM])
    assert len(harness.lines) == 1
    harness.advance(1, sending=[BEDROOM])  # second 240
    assert len(harness.lines) == 2


def test_sensor_is_matched_by_the_end_of_its_name():
    harness = Harness(SensorConfig("AB12", BEDROOM.address, "bedroom"))
    harness.advance(60, sending=[BEDROOM])
    assert [line["room"] for line in harness.lines] == ["bedroom"]


def test_unknown_sensor_is_ignored_and_not_logged(harness, caplog):
    names = ("GVH5075_AB12_X", "GVH5075_9999")
    harness.advance(60, sending=[SensorConfig(name, BEDROOM.address, "") for name in names])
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


def test_warning_does_not_need_a_tick_at_the_exact_second(harness, caplog):
    harness.elapsed = 599.9
    harness.collector.tick()
    assert caplog.messages == []
    harness.elapsed = 604.2
    harness.collector.tick()
    assert caplog.messages == ["bedroom: sensor has not been seen since the start 10 minutes ago"]


@pytest.mark.parametrize(
    ("seen", "warning"),
    [
        (True, "bedroom: sensor has been silent for 10 minutes"),
        (False, "bedroom: sensor has not been seen since the start 10 minutes ago"),
    ],
)
def test_return_before_the_next_tick_still_warns(harness, caplog, seen, warning):
    if seen:
        harness.send(BEDROOM, VALID, -60)
    harness.elapsed = 599.99
    harness.collector.tick()
    assert caplog.messages == []

    harness.elapsed = 600.5
    harness.send(BEDROOM, VALID, -60)
    harness.elapsed = 600.99
    harness.collector.tick()
    assert caplog.messages == [warning, "bedroom: sensor is back"]


def test_only_the_silent_sensor_warns(caplog):
    harness = Harness(BEDROOM, BATHROOM)
    harness.advance(600, sending=[BEDROOM])
    assert caplog.messages == ["bathroom: sensor has not been seen since the start 10 minutes ago"]


def test_debug_statistics_per_room(caplog):
    caplog.set_level(logging.DEBUG)
    harness = Harness(BEDROOM, BATHROOM)
    harness.advance(40, sending=[BEDROOM])
    harness.advance(80)
    assert caplog.messages == [
        "bedroom: 40 new advertisements in 60 s, last one 20.0 s ago",
        "bathroom: 0 new advertisements in 60 s, none since the start 60.0 s ago",
        "bedroom: 0 new advertisements in 60 s, last one 80.0 s ago",
        "bathroom: 0 new advertisements in 60 s, none since the start 120.0 s ago",
    ]
    assert {record.levelno for record in caplog.records} == {logging.DEBUG}


def test_debug_count_includes_invalid_advertisements(harness, caplog):
    caplog.set_level(logging.DEBUG)
    harness.advance(20, sending=[BEDROOM])
    harness.advance(40, sending=[BEDROOM], payload=SENSOR_ERROR)
    assert caplog.messages[-1] == "bedroom: 60 new advertisements in 60 s, last one 0.0 s ago"


def test_invalid_data_warns_once_and_is_not_silence(harness, caplog):
    harness.advance(700, sending=[BEDROOM], payload=SENSOR_ERROR)
    assert harness.lines == []
    assert caplog.messages == ["bedroom: ignoring invalid sensor data: the sensor reports an error"]


def test_repair_is_logged_after_10_minutes_of_valid_data(harness, caplog):
    harness.advance(1, sending=[BEDROOM], payload=SENSOR_ERROR)
    caplog.clear()
    harness.advance(599, sending=[BEDROOM])
    assert caplog.messages == []
    assert len(harness.lines) == 10  # valid readings are printed at once
    harness.advance(700, sending=[BEDROOM])
    assert caplog.messages == ["bedroom: sensor data has been valid again for 10 minutes"]

    harness.advance(1, sending=[BEDROOM], payload=SENSOR_ERROR)
    assert len(caplog.messages) == 2  # a new fault is reported again


def test_alternating_valid_and_invalid_data_cannot_fill_the_log(harness, caplog):
    for _ in range(3600):
        harness.advance(1, sending=[BEDROOM])
        harness.advance(1, sending=[BEDROOM], payload=SENSOR_ERROR)
    assert len(caplog.messages) == 1
    assert len(harness.lines) == 120
