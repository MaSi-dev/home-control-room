import json
from datetime import UTC, datetime, timedelta

import pytest

from home_control_room.server.readings import (
    END_OF_TIME,
    FIRST_TIME,
    HeatingReading,
    InvalidMessage,
    LightReading,
    Reading,
    Rejection,
    parse,
    parse_heating,
    parse_light,
    parse_rejection,
    problem_with_time,
)

SECOND = timedelta(seconds=1)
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
    return parse(json.dumps(VALID | changes).encode())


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
    reading = parse(lines[0].encode())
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
            parse_rejection(payload)


def test_rejection():
    def parse_text(**changes):
        document = {"time": "2030-01-01T11:59:58Z", "room": "attic", "reason": "jump"} | changes
        return parse_rejection(json.dumps(document).encode())

    expected = Rejection("attic", datetime(2030, 1, 1, 11, 59, 58, tzinfo=UTC))
    assert parse_text() == expected
    assert parse_text(reason="added by a newer collector") == expected
    with pytest.raises(InvalidMessage, match="room is not a name"):
        parse_text(room=None)
    with pytest.raises(InvalidMessage, match="time is impossible"):
        parse_text(time=LAST_DATE)
    with pytest.raises(InvalidMessage, match="not a JSON object"):
        parse_rejection(b"[]")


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
    assert parse_rejection(line.encode()).room == "Küche"
    document = json.loads(line)
    assert document.keys() == {"time", "room", "reason"}
    assert document["reason"] == reason
    # A worker from before this message skips it, and stores nothing.
    with pytest.raises(InvalidMessage, match="temperature is not a number"):
        parse(line.encode())


@pytest.mark.parametrize(
    "changes",
    [
        {"temperature": 20},
        {"temperature": -20.0, "humidity": 0},
        {"humidity": 100.0, "battery": 0},
        # Whether these are right depends on the clock, and the worker decides about that.
        {"time": FIRST_TIME.isoformat()},
        {"time": (END_OF_TIME - SECOND).isoformat()},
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
        ({"time": (FIRST_TIME - SECOND).isoformat()}, "time is impossible"),
        ({"time": END_OF_TIME.isoformat()}, "time is impossible"),
        ({"time": LAST_DATE}, "time is impossible"),
        ({"time": FIRST_DATE}, "time is impossible"),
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
        parse(json.dumps(document).encode())


@pytest.mark.parametrize(
    "payload", [b"", b"{", b"\xff\xff", b"[" * 100_000, b'{"battery": ' + b"9" * 5000 + b"}"]
)
def test_broken_json_is_rejected(payload):
    with pytest.raises(InvalidMessage, match="not valid JSON"):
        parse(payload)


@pytest.mark.parametrize("payload", [b"null", b"[]", b'"text"', b"5"])
def test_other_json_is_rejected(payload):
    with pytest.raises(InvalidMessage, match="not a JSON object"):
        parse(payload)


def test_error_does_not_quote_the_message():
    with pytest.raises(InvalidMessage) as error:
        parse_changed(time="private")
    assert "private" not in str(error.value)
    assert error.value.__suppress_context__


HEATING = {
    "time": "2030-01-01T11:59:58Z",
    "room": "bedroom",
    "temperature": 19.5,
    "target_temperature": 21,
    "valve_position": 35,
}


def parse_changed_heating(**changes):
    return parse_heating(json.dumps(HEATING | changes).encode())


def test_valid_message_about_heating():
    time = datetime(2030, 1, 1, 11, 59, 58, tzinfo=UTC)
    assert parse_changed_heating() == HeatingReading("bedroom", time, 19.5, 21, 35)
    assert parse_changed_heating(valve_position=None).valve_position is None
    assert parse_changed_heating(target_temperature=None).target_temperature is None
    for target in (5, 30):
        assert parse_changed_heating(target_temperature=target).target_temperature == target


def test_output_of_the_bosch_collector_is_valid():
    from home_control_room.collectors.bosch.collector import Reporter, RoomHeating, Snapshot

    lines = []
    time = datetime(2030, 1, 1, 12, 0, 0, 900_000, tzinfo=UTC)
    rooms = {"küche": RoomHeating(19.4, 20.5, None), "bad": RoomHeating(-3, None, 100)}
    Reporter(lines.append).report(Snapshot(time, rooms), 0)
    time = time.replace(microsecond=0)
    assert [parse_heating(line.encode()) for line in lines] == [
        HeatingReading("küche", time, 19.4, 20.5, None),
        HeatingReading("bad", time, -3, None, 100),
    ]


@pytest.mark.parametrize("name", HEATING)
def test_each_part_of_a_message_about_heating_is_needed(name):
    document = {key: value for key, value in HEATING.items() if key != name}
    with pytest.raises(InvalidMessage):
        parse_heating(json.dumps(document).encode())


@pytest.mark.parametrize(
    "changes",
    [
        {"temperature": None},
        {"temperature": float("nan")},
        {"temperature": 101},
        {"target_temperature": "21"},
        {"target_temperature": 4.9},
        {"target_temperature": 30.1},
        {"valve_position": 35.5},
        {"valve_position": True},
        {"valve_position": 101},
        {"valve_position": -1},
        {"room": "GVH5075_AB12"},
        {"room": ""},
        {"time": "2030-01-01T11:59:58"},
    ],
)
def test_wrong_values_about_heating(changes):
    with pytest.raises(InvalidMessage):
        parse_changed_heating(**changes)


def test_the_time_of_heating_is_never_in_the_future():
    """Its collector uses the same clock as the server."""
    message = parse_changed_heating()
    for offset, problem in (
        (timedelta(0), None),
        (timedelta(seconds=-1), "its time is in the future"),
        (timedelta(days=40), "its time is too long ago"),
    ):
        now = message.measured_at + offset
        assert problem_with_time(message, now=now, max_age=timedelta(days=31)) == problem


# Lights

LIGHT = {
    "time": "2030-01-01T11:59:58Z",
    "room": "bedroom",
    "light": "Ceiling",
    "on": True,
    "brightness": 60,
    "reachable": True,
}


def parse_changed_light(**changes):
    return parse_light(json.dumps(LIGHT | changes).encode())


@pytest.mark.parametrize(
    ("changes", "state"),
    [
        ({}, (True, True, 60)),
        ({"brightness": None}, (True, True, None)),
        ({"on": False, "brightness": None}, (True, False, None)),
        ({"reachable": False, "on": None, "brightness": None}, (False, None, None)),
    ],
)
def test_valid_message_about_a_light(changes, state):
    time = datetime(2030, 1, 1, 11, 59, 58, tzinfo=UTC)
    assert parse_changed_light(**changes) == LightReading("bedroom", "Ceiling", time, *state)


@pytest.mark.parametrize("name", LIGHT)
def test_each_part_of_a_message_about_a_light_is_needed(name):
    document = {key: value for key, value in LIGHT.items() if key != name}
    with pytest.raises(InvalidMessage):
        parse_light(json.dumps(document).encode())


@pytest.mark.parametrize(
    "changes",
    [
        {"on": 1},
        {"on": None},
        {"on": "true"},
        {"reachable": None},
        {"reachable": 1},
        {"reachable": False},  # then it cannot be on
        {"reachable": False, "on": None},  # nor have a brightness
        {"reachable": False, "on": False, "brightness": None},
        {"on": False},
        {"brightness": 0},
        {"brightness": 101},
        {"brightness": 59.5},
        {"brightness": True},
        {"light": ""},
        {"light": 65537},
        {"light": "a\nb"},
        {"light": "x" * 101},
        {"light": "00:00:5E:00:53:10"},
        {"room": "GVH5075_AB12"},
        {"time": "2030-01-01T11:59:58"},
    ],
)
def test_wrong_values_about_a_light(changes):
    with pytest.raises(InvalidMessage) as error:
        parse_changed_light(**changes)
    assert "5E:00:53" not in str(error.value)


def test_output_of_the_ikea_collector_is_valid():
    """All states that the invented gateway has."""
    from home_control_room.collectors.tradfri import simulator
    from home_control_room.collectors.tradfri.collector import Collector
    from home_control_room.collectors.tradfri.lights import LightState

    lines = []
    time = datetime(2030, 1, 1, 12, 0, 0, 900_700, tzinfo=UTC)
    collector = Collector(None, simulator.CHOSEN_LIGHTS, lines.append, utc_now=lambda: time)
    states = [
        LightState(True, True, 1),
        LightState(True, True, None),
        LightState(True, False, None),
        LightState(False, None, None),
    ]
    lights = list(simulator.CHOSEN_LIGHTS.values())
    for light, state in zip(lights, states, strict=True):
        assert parse_light(collector._message(light, state).encode()) == LightReading(
            light.room,
            light.name,
            time.replace(microsecond=900_000),
            state.is_reachable,
            state.is_on,
            state.brightness,
        )


def test_the_time_of_a_light_follows_the_same_rules():
    message = parse_changed_light()
    problem = problem_with_time(
        message, now=message.measured_at - timedelta(minutes=6), max_age=timedelta(days=31)
    )
    assert problem == "its time is in the future"
