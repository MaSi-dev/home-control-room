import json
from datetime import UTC, datetime, timedelta

import pytest

from home_control_room.server.readings import (
    InvalidMessage,
    Reading,
    Rejection,
    parse,
    parse_rejection,
)

NOW = datetime(2030, 1, 1, 12, tzinfo=UTC)
MAX_AGE = timedelta(days=31)
FIRST_DATE = "0001-01-01T00:00:00+23:59"
LAST_DATE = "9999-12-31T23:59:59-23:59"
VALID = {
    "time": "2030-01-01T11:59:58Z",
    "room": "bedroom",
    "temperature": 20.5,
    "humidity": 14.9,
    "battery": 100,
    "rssi": -61,
}


def parse_changed(**changes):
    return parse(json.dumps(VALID | changes).encode(), now=NOW, max_age=MAX_AGE)


def test_valid_message():
    assert parse_changed() == Reading(
        "bedroom", datetime(2030, 1, 1, 11, 59, 58, tzinfo=UTC), 20.5, 14.9, 100, -61
    )


def test_output_of_the_collector_is_valid():
    from home_control_room.collectors.govee.collector import Collector
    from home_control_room.collectors.govee.config import SensorConfig

    lines = []
    sensor = SensorConfig("AB12", "invented address", "Küche")
    collector = Collector([sensor], output=lines.append, report_interval=1e-9)
    collector.handle("Küche", bytes.fromhex("0080D0EC4B00"), -71)
    collector.tick()
    reading = parse(lines[0].encode(), now=datetime.now(UTC), max_age=MAX_AGE)
    assert (reading.room, reading.temperature, reading.humidity) == ("Küche", -5.3, 48.4)


@pytest.mark.parametrize("separator", [":", "-", "_", ".", " ", ""])
def test_room_with_an_address_or_sensor_name_is_not_stored(separator):
    private = separator.join(["02", "00", "00", "00", "00", "a1"])
    rejection = {"time": "2030-01-01T11:59:58Z", "reason": "jump"}
    for room in (private, private.upper(), f"attic {private}", "GVH5075_AB12"):
        with pytest.raises(InvalidMessage) as error:
            parse_changed(room=room)
        assert str(error.value) == "room contains an address or the name of a sensor"
        with pytest.raises(InvalidMessage, match="room contains an address"):
            payload = json.dumps(rejection | {"room": room}).encode()
            parse_rejection(payload, now=NOW, max_age=MAX_AGE)


def test_rejection():
    def parse_text(**changes):
        document = {"time": "2030-01-01T11:59:58Z", "room": "attic", "reason": "jump"} | changes
        return parse_rejection(json.dumps(document).encode(), now=NOW, max_age=MAX_AGE)

    expected = Rejection("attic", datetime(2030, 1, 1, 11, 59, 58, tzinfo=UTC))
    assert parse_text() == expected
    assert parse_text(reason="added by a newer collector") == expected
    with pytest.raises(InvalidMessage, match="room is not a name"):
        parse_text(room=None)
    with pytest.raises(InvalidMessage, match="in the future"):
        parse_text(time=LAST_DATE)
    with pytest.raises(InvalidMessage, match="not a JSON object"):
        parse_rejection(b"[]", now=NOW, max_age=MAX_AGE)


@pytest.mark.parametrize("reason", ["address", "jump"])
def test_rejections_of_the_collector_are_valid_and_contain_nothing_private(reason):
    from home_control_room.collectors.govee.collector import Collector
    from home_control_room.collectors.govee.config import SensorConfig

    lines = []
    sensor = SensorConfig("AB12", "invented address", "Küche")
    collector = Collector([sensor], send_rejection=lambda line: lines.append(line) or True)
    if reason == "address":
        collector.identify("GVH5075_AB12", "another address")
    else:
        collector.handle("Küche", bytes.fromhex("0080D0EC4B00"), -71)
        collector.handle("Küche", bytes.fromhex("0003215D6400"), -71)
    collector.tick()
    [line] = lines
    now = datetime.now(UTC)
    assert parse_rejection(line.encode(), now=now, max_age=MAX_AGE).room == "Küche"
    document = json.loads(line)
    assert document.keys() == {"time", "room", "reason"}
    assert document["reason"] == reason
    # A worker from before this message skips it, and stores nothing.
    with pytest.raises(InvalidMessage, match="temperature is not a number"):
        parse(line.encode(), now=now, max_age=MAX_AGE)


@pytest.mark.parametrize(
    "changes",
    [
        {"temperature": 20},
        {"temperature": -20.0, "humidity": 0},
        {"humidity": 100.0, "battery": 0},
        {"time": (NOW + timedelta(minutes=5)).isoformat()},
        {"time": (NOW - MAX_AGE).isoformat()},
        {"time": "2030-01-01T13:59:58+02:00"},
        {"room": "x" * 100},
        {"added_by_a_newer_collector": True},
    ],
)
def test_borderline_values_are_valid(changes):
    parse_changed(**changes)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"room": None}, "room is not a name"),
        ({"room": 7}, "room is not a name"),
        ({"room": " "}, "room is not a name"),
        ({"room": "bed\nroom"}, "room is not a name"),
        ({"room": "bed\0room"}, "room is not a name"),
        ({"room": "\ud800"}, "room is not a name"),
        ({"room": "x" * 101}, "room is too long"),
        ({"time": None}, "time is not a date"),
        ({"time": 1893499198}, "time is not a date"),
        ({"time": "yesterday"}, "time is not a date"),
        ({"time": "2030-01-01T11:59:58"}, "no time zone"),
        ({"time": (NOW + timedelta(minutes=5, seconds=1)).isoformat()}, "in the future"),
        ({"time": LAST_DATE}, "in the future"),
        ({"time": (NOW - MAX_AGE - timedelta(seconds=1)).isoformat()}, "too long ago"),
        ({"time": FIRST_DATE}, "too long ago"),
        ({"temperature": None}, "temperature is not a number"),
        ({"temperature": "20.5"}, "temperature is not a number"),
        ({"temperature": True}, "temperature is not a number"),
        ({"temperature": float("nan")}, "temperature is not a number"),
        ({"temperature": float("inf")}, "temperature is out of range"),
        ({"temperature": 100.1}, "temperature is out of range"),
        ({"temperature": -(10**400)}, "temperature is out of range"),
        ({"humidity": -0.1}, "humidity is out of range"),
        ({"humidity": 100.1}, "humidity is out of range"),
        ({"battery": 101}, "battery is out of range"),
        ({"battery": 50.0}, "battery is not a whole number"),
        ({"battery": False}, "battery is not a number"),
        ({"rssi": 40_000}, "rssi is out of range"),
        ({"rssi": [1]}, "rssi is not a number"),
    ],
)
def test_wrong_values_are_rejected(changes, message):
    with pytest.raises(InvalidMessage, match=message):
        parse_changed(**changes)


@pytest.mark.parametrize("field", VALID)
def test_all_fields_are_needed(field):
    document = {name: value for name, value in VALID.items() if name != field}
    with pytest.raises(InvalidMessage, match=field):
        parse(json.dumps(document).encode(), now=NOW, max_age=MAX_AGE)


@pytest.mark.parametrize(
    "payload", [b"", b"{", b"\xff\xff", b"[" * 100_000, b'{"battery": ' + b"9" * 5000 + b"}"]
)
def test_broken_json_is_rejected(payload):
    with pytest.raises(InvalidMessage, match="not valid JSON"):
        parse(payload, now=NOW, max_age=MAX_AGE)


@pytest.mark.parametrize("payload", [b"null", b"[]", b'"text"', b"5"])
def test_other_json_is_rejected(payload):
    with pytest.raises(InvalidMessage, match="not a JSON object"):
        parse(payload, now=NOW, max_age=MAX_AGE)


def test_error_does_not_quote_the_message():
    with pytest.raises(InvalidMessage) as error:
        parse_changed(time="private")
    assert "private" not in str(error.value)
    assert error.value.__suppress_context__
