"""What the thermostats report, in GET /api/rooms."""

from datetime import UTC, datetime, timedelta

import pytest

from home_control_room.server import humidity_check
from home_control_room.server.readings import HeatingReading, Reading, Rejection, parse_heating
from home_control_room.server.store import ReadingStore


@pytest.fixture
def add(owner):
    def add(minutes, temperature=19.5, target=21, valve=35, room="bedroom"):
        owner.execute("INSERT INTO rooms (name) VALUES (%s) ON CONFLICT DO NOTHING", [room])
        owner.execute(
            "INSERT INTO heating_readings SELECT id, now() - %s * interval '1 minute', %s, %s, %s "
            "FROM rooms WHERE name = %s",
            [minutes, temperature, target, valve, room],
        )

    return add


def get(resident, name="bedroom"):
    items = resident.get("/api/rooms").json()["items"]
    return next(room for room in items if room["name"] == name)


def test_the_latest_values_of_the_heating(resident, add):
    add(3, temperature=5, target=6, valve=7)
    add(2)
    add(2, room="attic", target=None, valve=None)
    heating = get(resident)["heating"]
    assert datetime.fromisoformat(heating.pop("measured_at")).tzinfo
    assert heating == {
        "temperature": 19.5,
        "target_temperature": 21,
        "valve_position": 35,
        "status": "ok",
    }
    unknown = get(resident, "attic")["heating"]
    assert unknown["target_temperature"] is unknown["valve_position"] is None


def test_a_room_can_exist_only_through_its_heating(resident, add):
    add(1)
    room = get(resident)
    assert (room["status"], room["latest"], room["open_ticket"]) == ("no_data", None, None)
    assert set(room["climate"].values()) == {None}
    assert resident.get(f"/api/rooms/{room['id']}/history?range=24h").json()["points"] == []


def test_heating_never_replaces_the_sensor(resident, add, owner):
    add(0, temperature=30)
    owner.execute("INSERT INTO readings VALUES (1, now() - interval '1 hour', 18, 50, 87, -66)")
    room = get(resident)
    assert (room["status"], room["latest"]["temperature"]) == ("silent", 18)
    assert room["heating"]["temperature"] == 30


@pytest.mark.parametrize(("minutes", "status"), [(9.9, "ok"), (10, "silent"), (9999, "silent")])
def test_old_values_are_called_old(resident, add, minutes, status):
    add(minutes)
    assert get(resident)["heating"]["status"] == status


DAY = 24 * 60


def names(resident):
    return [room["name"] for room in resident.get("/api/rooms").json()["items"]]


def test_a_room_with_only_heating_is_gone_after_a_week_without_values(resident, add):
    """It has another name now, or was left out."""
    add(7 * DAY - 1)
    add(7 * DAY + 1, room="old name")
    assert names(resident) == ["bedroom"]
    assert get(resident)["heating"]["status"] == "silent"
    add(0, room="old name")
    assert names(resident) == ["bedroom", "old name"]


def test_a_room_that_is_gone_does_not_return_when_its_history_is_deleted(resident, add, owner):
    add(400 * DAY)
    owner.execute("UPDATE rooms SET created_at = now() - interval '400 days'")
    assert names(resident) == []
    owner.execute("DELETE FROM heating_readings")
    assert names(resident) == []


def test_a_new_room_whose_values_have_a_wrong_time_is_not_gone(resident, add):
    add(-60)
    assert get(resident)["status"] == "no_data"


def test_a_room_with_a_sensor_is_never_gone(resident, worker_db, owner):
    """Not even if it never worked again after messages that had waited in the broker. These
    are older than the room itself, and are deleted some day."""
    now = datetime.now(UTC)
    old = now - timedelta(days=400)
    store = ReadingStore(worker_db)
    heating = HeatingReading("only heating", old, 19.5, 21, 35)
    reading = Reading("bathroom", old, 20, 50, 87, -66)
    store.save([reading, Rejection("attic", old), heating], now=now)
    owner.execute(
        "UPDATE rooms SET created_at = %s, humidity_checked_until = %s",
        [old + timedelta(hours=5), old - timedelta(hours=1)],
    )
    humidity_check.check_all(worker_db)
    assert names(resident) == ["attic", "bathroom"]
    assert store.delete_older_than(now - timedelta(days=365)) == 2
    assert names(resident) == ["attic", "bathroom"]
    # It is still a fault, also if the room has a heating that works.
    store.save([HeatingReading("bathroom", now, 19.5, 21, 35)], now=now)
    store.save([HeatingReading("only heating", now, 19.5, 21, 35)], now=now)
    rooms = {name: get(resident, name) for name in names(resident)}
    assert {room["status"] for room in rooms.values()} == {"no_data"}
    assert {name: room["had_sensor"] for name, room in rooms.items()} == {
        "attic": True,
        "bathroom": True,
        "only heating": False,
    }


def test_the_limits_of_a_room_that_is_gone_can_still_be_changed(admin, add):
    """Somebody can have opened its page before."""
    add(8 * DAY)
    limits = {"open_above": 70, "close_below": 60, "minutes": 30}
    answer = admin.put("/api/rooms/1/limits", json=limits)
    assert (answer.status_code, answer.json()["limits"]) == (200, limits)


def test_values_from_a_wrong_clock_are_not_shown(resident, add, owner):
    add(5)
    add(-1, temperature=30)
    assert get(resident)["heating"]["temperature"] == 19.5
    add(2, temperature=31)
    owner.execute("UPDATE heating_readings SET clock_was_wrong = true WHERE temperature = 31")
    assert get(resident)["heating"]["temperature"] == 19.5


def test_the_way_from_the_message_to_the_api(resident, worker_db, owner):
    (now,) = owner.execute("SELECT to_char(now(), 'YYYY-MM-DD\"T\"HH24:MI:SSOF:00')").fetchone()
    message = (
        f'{{"time": "{now}", "room": "küche", "temperature": 21.4, '
        '"target_temperature": 22, "valve_position": 0}'
    )
    ReadingStore(worker_db).save([parse_heating(message.encode())], now=datetime.now(UTC))
    heating = get(resident, "küche")["heating"]
    assert (heating["temperature"], heating["target_temperature"]) == (21.4, 22)
    assert heating["valve_position"] == 0


def test_the_api_has_no_way_to_change_the_heating(resident, admin):
    """There is no such path, and no request for a room accepts a target."""
    paths = resident.get("/api/rooms").json()["items"]
    assert paths == []
    for path in ("/api/heating", "/api/rooms/1/heating", "/api/rooms/1/target_temperature"):
        for method in ("post", "put", "patch", "delete"):
            assert getattr(admin, method)(path).status_code in (404, 405)
