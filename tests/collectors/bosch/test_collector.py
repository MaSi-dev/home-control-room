"""From the answers of the controller to the messages."""

import asyncio
import json
import logging
import time
from datetime import UTC, datetime, timedelta

import pytest
from support.bosch import ROOMS, connect
from support.fake_broker import wait_until

from home_control_room.collectors.bosch import client as client_module
from home_control_room.collectors.bosch import collector as collector_module
from home_control_room.collectors.bosch.client import DEVICES, LONG_POLLING, SERVICES
from home_control_room.collectors.bosch.collector import (
    Follower,
    Home,
    Reporter,
    RoomHeating,
    Snapshot,
    run,
)
from home_control_room.collectors.bosch.connection import ControllerError
from home_control_room.collectors.bosch.simulator import service
from home_control_room.collectors.publisher import Publisher
from home_control_room.mqtt import BOSCH_TOPIC

NOW = datetime(2030, 1, 1, 12, tzinfo=UTC)
CONTROL = "roomClimateControl_hz_1"


def device(name, room="hz_1", **values):
    """A thermostat, and only the control of a room has this name."""
    document = {"@type": "device", "id": name, "roomId": room, "status": "AVAILABLE"}
    if name == CONTROL:
        kind = {"deviceModel": "ROOM_CLIMATE_CONTROL", "deviceServiceIds": ["RoomClimateControl"]}
    else:
        kind = {"deviceModel": "TRV_GEN2", "deviceServiceIds": ["ValveTappet"]}
    return document | kind | values


def target(value, name=CONTROL):
    return service(name, "RoomClimateControl", "x", {"setpointTemperature": value})


def temperature(value, name=CONTROL):
    return service(name, "TemperatureLevel", "x", {"temperature": value})


def valve(value, name="valve_1"):
    return service(name, "ValveTappet", "x", {"position": value})


@pytest.fixture
def home():
    """A bedroom with two thermostats."""
    home = Home({"hz_1": "bedroom"})
    home.replace(
        [device(CONTROL), device("valve_1"), device("valve_2")],
        [
            target(20),
            temperature(19.04),
            temperature(19, "valve_1"),
            temperature(19, "valve_2"),
            valve(10),
            valve(35, "valve_2"),
        ],
    )
    return home


def test_the_valve_that_is_open_the_most_counts(home):
    assert home.rooms() == {"bedroom": RoomHeating(19.0, 20, 35)}
    home.apply(valve(80))
    assert home.rooms()["bedroom"].valve_position == 80


def test_events_change_only_their_value(home):
    home.apply(target(22.5))
    home.apply(temperature(18))
    assert home.rooms() == {"bedroom": RoomHeating(18, 22.5, 35)}


def test_the_target_temperature_can_be_text(home):
    """As in the documentation of Bosch."""
    home.apply(target("21.5"))
    assert home.rooms()["bedroom"].target_temperature == 21.5
    home.apply(target("5.0"))
    assert home.rooms()["bedroom"].target_temperature == 5


@pytest.mark.parametrize("value", [-30, 4.9, 30.1, 99, "99", "", None])
def test_an_impossible_target_is_unknown_and_the_rest_stays(home, value):
    """Bosch documents 5 to 30 °C."""
    home.apply(target(value))
    assert home.rooms() == {"bedroom": RoomHeating(19.0, None, 35)}
    for limit in (5, 30):
        home.apply(target(limit))
        assert home.rooms() == {"bedroom": RoomHeating(19.0, limit, 35)}


def test_without_a_target_the_rest_stays(home):
    home.apply({"@type": "DeviceServiceData", "id": "RoomClimateControl", "deviceId": CONTROL,
                "deleted": True})  # fmt: skip
    assert home.rooms() == {"bedroom": RoomHeating(19.0, None, 35)}


def test_a_room_without_valves_has_no_position(home):
    for name in ("valve_1", "valve_2"):
        home.apply({"@type": "DeviceServiceData", "id": "ValveTappet", "deviceId": name,
                    "deleted": True})  # fmt: skip
    assert home.rooms() == {"bedroom": RoomHeating(19.0, 20, None)}


def test_a_closed_valve_is_not_an_unknown_one(home):
    home.apply(valve(0))
    home.apply(valve(0, "valve_2"))
    assert home.rooms()["bedroom"].valve_position == 0


@pytest.mark.parametrize(
    "event",
    [
        {"@type": "device", "id": "valve_2", "deleted": True},
        {"@type": "device", "id": CONTROL, "deleted": True},
        device("valve_2", room="hz_9"),
        device("valve_2", room=None),
        # Nobody knows what this is now.
        {"@type": "device", "id": "valve_2", "roomId": "hz_1", "status": "AVAILABLE"},
        {"@type": "room", "id": "hz_1", "deleted": True},
    ],
)
def test_a_room_that_loses_a_device_is_unknown_until_everything_was_read(home, event):
    """Nobody knows whether the values of the controller still belong to something."""
    assert not home.is_outdated
    home.apply(event)
    home.apply(temperature(19))
    assert (home.is_outdated, home.rooms()) == (True, {})
    home.replace([device(CONTROL), device("valve_1")], [target(20), temperature(19), valve(10)])
    assert (home.is_outdated, home.rooms()) == (False, {"bedroom": RoomHeating(19, 20, 10)})


@pytest.mark.parametrize(
    "event",
    [
        {"@type": "room", "id": "hz_1", "name": "Invented"},
        {"@type": "room", "id": "hz_9", "deleted": True},
        {"@type": "room", "id": ["hz_1"], "deleted": True},
        {"@type": "device", "id": "lamp", "deleted": True},
        device("lamp", deviceModel="LAMP", deviceServiceIds=["PowerSwitch"]),
        device("valve_9", room="hz_9"),
    ],
)
def test_other_devices_and_rooms_change_nothing(home, event):
    before = home.rooms()
    home.apply(event)
    assert (home.is_outdated, home.rooms()) == (False, before)


@pytest.mark.parametrize(
    "kind",
    [
        {"deviceServiceIds": ["BatteryLevel"]},  # only its model says that it is one
        {"deviceModel": "RTH2_230", "deviceServiceIds": []},
        {"deviceModel": "NEW", "deviceServiceIds": ["ValveTappet"]},
        {"deviceModel": None, "deviceServiceIds": ["ValveTappet"]},
        {"deviceModel": "THB", "deviceServiceIds": None},
    ],
)
def test_a_thermostat_counts_also_without_a_temperature_of_its_own(kind):
    """The control of the room still has an old one if the thermostat cannot be reached."""
    home = Home({"hz_1": "bedroom"})
    services = [target(20), temperature(19)]
    home.replace([device(CONTROL), device("one", **kind)], services)
    assert home.rooms() == {"bedroom": RoomHeating(19, 20, None)}
    home.replace([device(CONTROL), device("one", status="UNAVAILABLE", **kind)], services)
    assert home.rooms() == {}


def test_a_control_without_any_thermostat_has_no_current_temperature(home):
    """Also not if another device of the room measures one."""
    smoke = device("smoke", deviceModel="TWINGUARD", deviceServiceIds=["TemperatureLevel"])
    home.replace([device(CONTROL), smoke], [target(20), temperature(19), temperature(19, "smoke")])
    assert home.rooms() == {}


@pytest.mark.parametrize("before", [None, "hz_9", "no room"])
@pytest.mark.parametrize("name", ["valve_3", CONTROL])
def test_a_room_that_gets_a_device_is_unknown_until_everything_was_read(home, before, name):
    """It is new, or it comes from a room that was left out or from none."""
    devices, services = [device(CONTROL), device("valve_1")], [target(20), temperature(18.3)]
    others = [one for one in devices if one["id"] != name]
    if before:
        others.append(device(name, room=None if before == "no room" else before))
    home.replace(others, services)
    assert not home.is_outdated
    home.apply(device(name))
    home.apply(temperature(18.3))
    assert (home.is_outdated, home.rooms()) == (True, {})
    home.replace([*devices, device("valve_3")], [target(20), temperature(24), valve(90, "valve_3")])
    assert (home.is_outdated, home.rooms()) == (False, {"bedroom": RoomHeating(24, 20, 90)})


def test_after_a_move_between_two_rooms_both_are_unknown():
    home = Home({"hz_1": "bedroom", "hz_2": "attic", "hz_3": "hall"})
    devices, services = [], []
    for room in ("hz_1", "hz_2", "hz_3"):
        control = f"roomClimateControl_{room}"
        kind = {"deviceModel": "ROOM_CLIMATE_CONTROL", "deviceServiceIds": ["RoomClimateControl"]}
        devices += [device(control, room, **kind), device(f"valve_{room}", room)]
        services += [target(20, control), temperature(19, control)]
    home.replace([*devices, device("moving", "hz_1")], services)
    assert home.rooms().keys() == {"bedroom", "attic", "hall"}
    home.apply(device("moving", "hz_2"))
    assert home.rooms().keys() == {"hall"}
    home.replace([*devices, device("moving", "hz_2")], services)
    assert home.rooms().keys() == {"bedroom", "attic", "hall"}


@pytest.mark.parametrize(
    ("before", "after"), [("UNAVAILABLE", "AVAILABLE"), ("AVAILABLE", "UNAVAILABLE")]
)
@pytest.mark.parametrize("name", ["valve_1", CONTROL])
def test_a_device_that_can_or_cannot_be_reached_again_needs_a_read(home, before, after, name):
    """Until then, the temperature of the room can be from the time before."""
    others = [device(one) for one in (CONTROL, "valve_1") if one != name]
    services = [target(20), temperature(18.3)]
    home.replace([*others, device(name, status=before)], services)
    home.apply(device(name, status=before))  # the same again
    assert not home.is_outdated
    home.apply(device(name, status=after))
    assert (home.is_outdated, home.rooms()) == (True, {})


def test_a_thermostat_that_cannot_be_reached_gives_no_old_value(home):
    services = [target(20), temperature(19), valve(10), valve(35, "valve_2")]
    devices = [device(CONTROL), device("valve_1"), device("valve_2", status="UNAVAILABLE")]
    home.replace(devices, services)
    assert home.rooms()["bedroom"].valve_position == 10


def test_a_room_whose_thermostats_all_cannot_be_reached_is_unknown(home):
    """The controller itself still has the last temperature, for hours or days."""
    devices = [device(name, status="UNAVAILABLE") for name in ("valve_1", "valve_2")]
    home.replace([device(CONTROL), *devices], [target(20), temperature(19)])
    assert home.rooms() == {}


@pytest.mark.parametrize(
    "event",
    [
        {"@type": "DeviceServiceData", "id": "TemperatureLevel", "deviceId": CONTROL,
         "deleted": True},
        device(CONTROL, status="UNAVAILABLE"),
        device(CONTROL, status=None),
    ],
)  # fmt: skip
def test_without_a_current_temperature_the_room_is_unknown(home, event):
    home.apply(event)
    assert home.rooms() == {}


@pytest.mark.parametrize(
    "value",
    [
        None,
        True,
        float("nan"),
        1e999,
        -300,
        500,
        [],
        {},
        "",
        "warm",
        "NaN",
        "1e1",
        "19,5",
        " 19",
        "500",
    ],
)
def test_an_impossible_value_is_unknown(home, value):
    home.apply(temperature(value))
    assert home.rooms() == {}
    home.apply(temperature(19))
    home.apply(valve(value, "valve_2"))
    assert home.rooms()["bedroom"].valve_position == 10


@pytest.mark.parametrize(
    "event",
    [
        {},
        {"@type": "message"},
        {"@type": "device"},
        {"@type": "device", "id": 7, "roomId": "hz_1"},
        {"@type": "device", "id": "lamp", "roomId": ["hz_1"]},
        {"@type": "DeviceServiceData"},
        {"@type": "DeviceServiceData", "id": ["ValveTappet"], "deviceId": "valve_1"},
        {"@type": "DeviceServiceData", "id": "ValveTappet", "deviceId": None},
        {"@type": "DeviceServiceData", "id": "ValveTappet", "deviceId": "valve_2"},  # no state
        {"@type": "DeviceServiceData", "id": "ValveTappet", "deviceId": "valve_2", "state": 5},
        {"@type": "DeviceServiceData", "id": "PowerSwitch", "deviceId": "lamp",
         "state": {"switchState": "ON"}},
        valve(99, "a thermostat that nobody has announced"),
    ],
)  # fmt: skip
def test_strange_and_unknown_events_change_nothing(home, event):
    before = home.rooms()
    home.apply(event)
    assert home.rooms() == before


def test_other_rooms_are_ignored(home):
    home.replace([device(CONTROL, room="hz_2")], [target(20), temperature(19)])
    assert home.rooms() == {}


# The thread that follows the controller


@pytest.fixture
def follow(controller, tmp_path, certificates):
    """Return a function that starts a follower with short times."""
    started = []

    def follow(rooms=ROOMS, **options):
        client = connect(controller, tmp_path, certificates.root)
        follower = Follower(client, rooms, **{"pause": 0.01, "retry_delay": 0.02, **options})
        started.append(follower)
        follower.start()
        return follower

    yield follow
    for follower in started:
        follower.stop()
        assert not follower.is_running


def reads(controller):
    return sum(request.path == SERVICES for request in controller.requests)


def test_everything_is_read_only_once_and_then_followed(controller, follow):
    follower = follow()
    wait_until(lambda: follower.latest)
    assert set(follower.latest.rooms) == set(ROOMS.values())
    controller.send(temperature(12.3))
    wait_until(lambda: follower.latest.rooms["bedroom"].temperature == 12.3)
    assert reads(controller) == 1


def test_everything_is_read_again_after_an_hour(controller, follow):
    late = [0.0]
    follower = follow(monotonic=lambda: time.monotonic() + late[0])
    wait_until(lambda: follower.latest)
    time.sleep(0.2)
    assert reads(controller) == 1
    late[0] = collector_module.READ_INTERVAL
    wait_until(lambda: reads(controller) == 2)
    assert controller.subscriptions == 1


def test_news_that_were_lost_with_the_connection_are_read_again(controller, follow):
    """The controller gives them only once. The old values must never be confirmed after that."""
    follower = follow()
    wait_until(lambda: follower.latest)
    confirmed = []
    real_confirm = follower._confirm

    def confirm():
        real_confirm()
        if not controller.loses_news:
            confirmed.append(follower.latest.rooms["bedroom"].target_temperature)

    room = controller.rooms[0]
    room.target = 25.5
    controller.loses_news = True
    follower._confirm = confirm
    controller.send(*room.services())
    wait_until(lambda: len(confirmed) >= 3)
    assert set(confirmed) == {25.5}
    assert reads(controller) == 2


def test_a_deleted_thermostat_leads_to_a_complete_read(controller, follow, caplog):
    """The control of the room keeps its values, and nobody measures them any more."""
    follower = follow()
    wait_until(lambda: follower.latest)
    room = controller.rooms[0]
    (_, thermostat) = room.devices()
    room.valves = 0
    controller.send({"@type": "device", "id": thermostat["id"], "deleted": True})
    wait_until(lambda: "bedroom" not in follower.latest.rooms)
    assert set(follower.latest.rooms) == {"living_room", "bathroom"}
    assert reads(controller) == 2
    assert caplog.text.count("bedroom: the controller has no current temperature") == 1
    room.valves = 1
    controller.send(thermostat, *room.services())
    wait_until(lambda: "bedroom" in follower.latest.rooms)


def test_the_old_value_of_a_room_that_gets_a_thermostat_is_never_confirmed(controller, follow):
    """Nobody measured the temperature there before, and the controller sends only the move."""
    room = controller.rooms[0]
    room.valves = 0
    follower = follow()
    wait_until(lambda: follower.latest)
    assert "bedroom" not in follower.latest.rooms
    seen = []
    real_confirm = follower._confirm

    def confirm():
        real_confirm()
        if heating := follower.latest.rooms.get("bedroom"):
            seen.append(heating.temperature)

    follower._confirm = confirm
    room.temperature, room.valves = 24, 1
    controller.send(room.devices()[1])
    wait_until(lambda: len(seen) >= 3)
    assert set(seen) == {24}
    assert reads(controller) == 2


def test_values_that_have_not_changed_are_still_confirmed(follow):
    follower = follow()
    wait_until(lambda: follower.latest)
    first = follower.latest
    wait_until(lambda: follower.latest.time > first.time)
    assert follower.latest.rooms == first.rooms


def test_an_ended_subscription_is_normal(controller, follow, caplog):
    follower = follow()
    wait_until(lambda: follower.latest)
    with caplog.at_level(logging.INFO):
        controller.forget_subscriptions()
        wait_until(lambda: reads(controller) == 2)
    assert "Starting a new one" in caplog.text
    assert not [record for record in caplog.records if record.levelno > logging.INFO]


@pytest.mark.parametrize("path", [DEVICES, SERVICES, LONG_POLLING])
@pytest.mark.parametrize(
    "fault",
    [
        (500, {}),
        (200, {"a": "secret name"}),
        (200, "secret name"),
        (200, b"secret name"),
        (200, None),
        (200, b""),
    ],
)
def test_the_follower_recovers_from_wrong_answers(controller, follow, caplog, path, fault):
    controller.faults[path] = [fault]
    follower = follow()
    wait_until(lambda: follower.latest and follower.latest.rooms)
    controller.faults[path] = [fault]
    wait_until(lambda: not controller.faults[path] or path != LONG_POLLING)
    last = follower.latest.time
    wait_until(lambda: follower.latest.time > last)
    assert set(follower.latest.rooms) == set(ROOMS.values())
    assert "secret" not in caplog.text


@pytest.mark.parametrize("error", ["secret name", {"code": 5, "message": "secret name"}])
def test_the_follower_recovers_from_refused_calls(controller, follow, caplog, error):
    controller.faults[LONG_POLLING] = [(200, [{"jsonrpc": "2.0", "error": error}])]
    follower = follow()
    wait_until(lambda: follower.latest)
    assert "it refused a call of long polling" in caplog.text
    assert "secret" not in caplog.text


def test_an_outage_is_logged_once_and_old_values_are_not_confirmed(controller, follow, caplog):
    follower = follow()
    wait_until(lambda: follower.latest)
    controller.faults[LONG_POLLING] = [(503, {})] * 4
    wait_until(lambda: len(controller.faults[LONG_POLLING]) == 1)
    warnings = [r.message for r in caplog.records if r.levelno == logging.WARNING]
    assert warnings == [
        "no values from the controller, trying again: it answered with the error 503"
    ]
    last = follower.latest.time
    wait_until(lambda: follower.latest.time > last)


def test_the_waiting_time_grows_and_starts_again_after_success(controller, follow, monkeypatch):
    """A controller that is switched off for days gets one attempt every 5 minutes."""
    monkeypatch.setattr(collector_module, "MAX_RETRY_DELAY", 0.4)
    waits = []
    follower = follow()
    wait_until(lambda: follower.latest)
    real_wait = follower._stop.wait

    def wait(seconds):
        waits.append(seconds)
        real_wait(0.001)

    def after_errors():
        return [seconds for seconds in waits if seconds != 0.01]

    monkeypatch.setattr(follower._stop, "wait", wait)
    # One of them is for the attempt to end the old subscription.
    controller.faults[LONG_POLLING] = [(503, {})] * 8
    wait_until(lambda: len(after_errors()) == 7 and waits[-1] == 0.01)
    assert after_errors() == [0.02 * factor for factor in (1, 2, 4, 8, 16)] + [0.4, 0.4]
    controller.faults[LONG_POLLING] = [(503, {})]
    wait_until(lambda: len(after_errors()) == 8)
    assert after_errors()[-1] == 0.02


def test_a_room_without_values_is_logged_once_with_our_name(controller, follow, caplog):
    caplog.set_level(logging.INFO)
    follower = follow({"hz_1": "bedroom", "hz_gone": "attic"})
    wait_until(lambda: follower.latest)
    last = follower.latest.time
    wait_until(lambda: follower.latest.time > last)
    assert set(follower.latest.rooms) == {"bedroom"}
    assert caplog.text.count("attic: the controller has no current temperature") == 1
    assert "hz_" not in caplog.text


def test_no_name_or_id_of_the_controller_is_logged(controller, follow, caplog):
    caplog.set_level(logging.DEBUG)
    follower = follow()
    wait_until(lambda: follower.latest)
    controller.forget_subscriptions()
    wait_until(lambda: reads(controller) == 2)
    controller.faults[LONG_POLLING] = [(500, {})]
    wait_until(lambda: not controller.faults[LONG_POLLING])
    follower.stop()
    assert caplog.records
    for private in ("hz_", "Schlafzimmer", "00-00", "127.0", "oss_", "hdm", "serial", "simulated-"):
        assert private not in caplog.text


def test_an_unexpected_error_ends_the_thread_without_details(controller, follow, caplog):
    def fail(event):
        raise KeyError("secret name")

    follower = follow()
    wait_until(lambda: follower.latest)
    follower._home.apply = fail
    controller.send(temperature(1))
    wait_until(lambda: not follower.is_running)
    (error,) = [record.message for record in caplog.records if record.levelno == logging.ERROR]
    assert error.startswith("unexpected error: KeyError in test_collector.py, line ")
    assert "secret" not in caplog.text


def test_stop_does_not_wait_for_the_controller(controller, follow):
    controller.max_wait = 30
    follower = follow()
    wait_until(lambda: follower.latest)
    begin = time.monotonic()
    follower.stop()
    assert time.monotonic() - begin < 3
    assert not follower.is_running
    assert controller.subscriptions == 0


def test_the_client_accepts_an_answer_that_is_not_in_a_list(controller, tmp_path, certificates):
    client = connect(controller, tmp_path, certificates.root)
    controller.faults[LONG_POLLING] = [
        (200, {"jsonrpc": "2.0", "result": "name"}),
        (200, {"jsonrpc": "2.0", "result": None}),
        (200, {"jsonrpc": "2.0", "result": 5}),
        (200, {"jsonrpc": "2.0"}),
    ]
    assert client.subscribe() == "name"
    assert client.poll("name") == []
    for _ in range(2):
        with pytest.raises(ControllerError):
            client.poll("name")
    client.close()


def test_each_request_says_the_version_of_the_api(controller, follow):
    follower = follow()
    wait_until(lambda: follower.latest)
    versions = {request.headers.get("api-version") for request in controller.requests[1:]}
    assert versions == {"3.2"}


def test_a_question_waits_longer_than_the_controller():
    assert client_module.POLL_TIME < client_module.POLL_TIME + client_module.TIMEOUT < 60


# The messages


def snapshot(seconds, **rooms):
    return Snapshot(NOW + timedelta(seconds=seconds), rooms)


def test_the_message():
    lines = []
    Reporter(lines.append).report(snapshot(0.9, küche=RoomHeating(21.4, 22, None)), 0)
    assert lines == [
        '{"time": "2030-01-01T12:00:00Z", "room": "küche", "temperature": 21.4, '
        '"target_temperature": 22, "valve_position": null}'
    ]


def test_one_message_per_room_and_minute():
    lines = []
    reporter = Reporter(lines.append)
    rooms = {"bedroom": RoomHeating(19, 20, 10), "kitchen": RoomHeating(21, 21, 0)}
    reporter.report(None, 0)
    assert lines == []
    for second in range(180):
        reporter.report(snapshot(second, **rooms), 1000 + second)
    assert [json.loads(line)["room"] for line in lines] == ["bedroom", "kitchen"] * 3
    times = [json.loads(line)["time"][11:19] for line in lines[::2]]
    assert times == ["12:00:00", "12:01:00", "12:02:00"]


def test_nothing_is_sent_twice_when_the_controller_is_gone():
    lines = []
    reporter = Reporter(lines.append)
    old = snapshot(0, bedroom=RoomHeating(19, 20, 10))
    for second in range(0, 7200, 10):
        reporter.report(old, second)
    assert len(lines) == 1
    reporter.report(snapshot(7200, bedroom=RoomHeating(19, 20, 10)), 7200)
    assert len(lines) == 2


def collect(broker, follower, tmp_path, until):
    """Run the whole collector until something is true."""

    async def main():
        stop = asyncio.Event()
        task = asyncio.create_task(
            run(
                follower,
                Publisher(broker.settings, BOSCH_TOPIC),
                stop,
                interval=0.05,
                healthy_file=tmp_path / "healthy",
            )
        )
        async with asyncio.timeout(10):
            while not until() and not task.done():  # noqa: ASYNC110
                await asyncio.sleep(0.01)
            stop.set()
            return await task

    return asyncio.run(main())


@pytest.fixture
def prepared(controller, tmp_path, certificates, monkeypatch):
    monkeypatch.setattr(collector_module, "CHECK_INTERVAL", 0.01)
    client = connect(controller, tmp_path, certificates.root)
    return Follower(client, ROOMS, pause=0.01, retry_delay=0.02)


def test_the_values_reach_the_broker(broker, prepared, tmp_path):
    healthy = tmp_path / "healthy"
    seen = []

    def until():
        seen.append(healthy.exists())
        return len(broker.published) >= 6

    assert collect(broker, prepared, tmp_path, until) is True
    assert {topic for topic, _ in broker.published} == {"hcr/heating/bosch"}
    documents = [json.loads(line) for _, line in broker.published]
    assert {document["room"] for document in documents} == set(ROOMS.values())
    assert set(documents[0]) == {
        "time", "room", "temperature", "target_temperature", "valve_position",
    }  # fmt: skip
    assert any(seen)
    assert not healthy.exists()


def test_the_program_is_healthy_without_a_controller(broker, prepared, controller, tmp_path):
    """Otherwise a controller that is switched off would stop an update of the server."""
    controller.faults[LONG_POLLING] = [(503, {})] * 10_000
    healthy = tmp_path / "healthy"
    assert collect(broker, prepared, tmp_path, healthy.exists) is True
    assert broker.published == []


def test_the_program_ends_if_the_thread_fails(broker, prepared, tmp_path):
    prepared._home.replace = None
    assert collect(broker, prepared, tmp_path, lambda: False) is False
