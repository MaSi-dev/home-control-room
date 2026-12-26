"""What the lights report, in GET /api/rooms."""

from datetime import UTC, datetime

import pytest

from home_control_room.server import rooms
from home_control_room.server.readings import parse_light
from home_control_room.server.store import ReadingStore


@pytest.fixture
def add(owner):
    def add(minutes, name="Ceiling", *, room="bedroom", on=True, brightness=60, since=None):
        """`minutes` ago was the last message, and `since` minutes ago the first."""
        owner.execute("INSERT INTO rooms (name) VALUES (%s) ON CONFLICT DO NOTHING", [room])
        owner.execute(
            "INSERT INTO light_states SELECT id, %s, now() - %s * interval '1 minute', "
            "now() - %s * interval '1 minute', %s, %s, %s FROM rooms WHERE name = %s",
            [
                *(name, minutes if since is None else since, minutes),
                *(on is not None, on, brightness if on else None, room),
            ],
        )

    return add


def get(resident, name="bedroom"):
    items = resident.get("/api/rooms").json()["items"]
    return next(room for room in items if room["name"] == name)


def names(resident, room="bedroom"):
    return [light["name"] for light in get(resident, room)["lights"]]


def test_the_latest_state_of_each_light(resident, add):
    add(10, since=20, on=False)
    add(1, since=9)
    add(1, "Mirror", brightness=None)
    add(1, "Bed", on=False)
    add(1, "Shelf", on=None)
    add(1, room="attic", on=False)
    lights = get(resident)["lights"]
    times = [datetime.fromisoformat(light.pop("measured_at")) for light in lights]
    assert all(time.tzinfo for time in times)
    now = datetime.fromisoformat(resident.get("/api/rooms").json()["server_time"])
    assert all(55 < (now - time).total_seconds() < 90 for time in times)
    ok = {"status": "ok"}
    assert lights == [
        {"name": "Bed", "reachable": True, "on": False, "brightness": None} | ok,
        {"name": "Ceiling", "reachable": True, "on": True, "brightness": 60} | ok,
        {"name": "Mirror", "reachable": True, "on": True, "brightness": None} | ok,
        {"name": "Shelf", "reachable": False, "on": None, "brightness": None} | ok,
    ]
    assert [light["on"] for light in get(resident, "attic")["lights"]] == [False]


def test_the_app_never_reads_all_old_states(resident, add, owner):
    """It asks every 30 seconds, and a light can have thousands of them."""
    add(1, "Bed", room="attic", on=False)
    add(1)
    owner.execute(
        "INSERT INTO light_states SELECT room_id, light, day, day, true, true, 1 "
        "FROM light_states, generate_series("
        "now() - interval '300 days', now() - interval '1 day', '1 hour') AS day"
    )
    owner.execute("ANALYZE light_states")
    plan = "\n".join(line for (line,) in owner.execute("EXPLAIN " + rooms._ROOMS))
    assert "light_states_pkey" in plan
    assert "Seq Scan on light_states" not in plan
    assert [light["brightness"] for light in get(resident)["lights"]] == [60]
    assert [light["on"] for light in get(resident, "attic")["lights"]] == [False]


def test_a_room_can_exist_only_through_its_lights(resident, add):
    add(1)
    room = get(resident)
    assert (room["status"], room["latest"], room["heating"]) == ("no_data", None, None)
    assert room["open_ticket"] is None


@pytest.mark.parametrize(("minutes", "status"), [(9.9, "ok"), (10, "silent"), (9999, "silent")])
def test_old_states_are_called_old(resident, add, minutes, status):
    add(minutes)
    assert [light["status"] for light in get(resident)["lights"]] == [status]


def test_a_light_that_was_removed_disappears_after_a_day(resident, add):
    day = 24 * 60
    add(day + 10, "Removed")
    add(day + 2, "Missing")
    assert names(resident) == ["Missing", "Removed"]  # all are silent: this is an outage
    add(5, room="attic")
    assert names(resident) == ["Missing"]
    add(1, room="hall")
    assert names(resident) == []


def test_states_from_a_wrong_clock_are_not_shown(resident, add):
    """Not even from the next minutes, because the collector has the clock of this computer."""
    add(5, on=False)
    add(-1)
    add(-60)
    add(-2, since=4)
    (light,) = get(resident)["lights"]
    assert (light["on"], light["status"]) == (False, "ok")


def test_the_way_from_the_message_to_the_api(resident, worker_db, owner):
    (now,) = owner.execute("SELECT to_char(now(), 'YYYY-MM-DD\"T\"HH24:MI:SSOF:00')").fetchone()
    message = (
        f'{{"time": "{now}", "room": "küche", "light": "Über dem \\"Herd\\"", "on": true, '
        '"brightness": 7, "reachable": true}'
    )
    ReadingStore(worker_db).save([parse_light(message.encode())], now=datetime.now(UTC))
    (light,) = get(resident, "küche")["lights"]
    assert (light["name"], light["on"], light["brightness"]) == ('Über dem "Herd"', True, 7)


def test_lights_are_only_for_users(browser, add):
    add(1)
    answer = browser.get("/api/rooms")
    assert answer.status_code == 401
    assert "Ceiling" not in answer.text


def test_the_api_has_no_way_to_change_a_light(resident, admin):
    for path in ("/api/lights", "/api/lights/1", "/api/rooms/1/lights", "/api/rooms/1/lights/1"):
        assert resident.get(path).status_code == 404
        for method in ("post", "put", "patch", "delete"):
            assert getattr(admin, method)(path).status_code in (404, 405)
