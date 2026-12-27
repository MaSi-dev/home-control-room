import json
from datetime import UTC, datetime, timedelta

import pytest
from support.browser import problem

from home_control_room.server import humidity_check, rooms
from home_control_room.server.readings import Reading, parse_rejection
from home_control_room.server.store import ReadingStore

numbers = range  # the name of a parameter below


def add_readings(owner, room, *readings):
    """Each reading is (minutes ago, temperature, humidity)."""
    owner.execute("INSERT INTO rooms (name) VALUES (%s) ON CONFLICT DO NOTHING", [room])
    for minutes, temperature, humidity in readings:
        owner.execute(
            "INSERT INTO readings SELECT id, now() - %s * interval '1 minute', %s, %s, 87, -66 "
            "FROM rooms WHERE name = %s",
            [minutes, temperature, humidity, room],
        )


def test_rooms_follow_the_contract(resident, owner):
    add_readings(owner, "kitchen")
    add_readings(owner, "living_room", (1, 21.5, 45), (2, 30, 30))
    add_readings(owner, "bathroom", (10, 22, 50))
    add_readings(owner, "bedroom", (9.9, 18, 50))
    body = resident.get("/api/rooms").json()
    assert [(room["name"], room["status"]) for room in body["items"]] == [
        ("bathroom", "silent"),
        ("bedroom", "ok"),
        ("kitchen", "no_data"),
        ("living_room", "ok"),
    ]
    now = datetime.fromisoformat(body["server_time"])
    assert abs(now - datetime.now(UTC)) < timedelta(seconds=10)
    living_room = body["items"][3]
    measured_at = living_room["latest"].pop("measured_at")
    assert timedelta(0) <= now - datetime.fromisoformat(measured_at) < timedelta(minutes=2)
    assert living_room == {
        "id": living_room["id"],
        "name": "living_room",
        "status": "ok",
        "had_sensor": False,  # the worker notes it, see test_store.py
        "latest": {"temperature": 21.5, "humidity": 45.0, "battery": 87, "rssi": -66},
        "climate": {
            "dew_point": 9.1,
            "absolute_humidity": 8.5,
            "known_hours": 1,  # not enough for an estimate
            "damp_hours": None,
            "surface_humidity": None,
            "mould_risk": None,
        },
        "heating": None,
        "lights": [],
        "limits": {"open_above": 65.0, "close_below": 60.0, "minutes": 30},
        "open_ticket": None,
    }
    assert body["items"][2]["latest"] is None
    assert set(body["items"][2]["climate"].values()) == {None}


def test_values_from_a_wrong_clock_do_not_hide_the_new_ones(resident, owner):
    add_readings(owner, "bathroom", (-60 * 24, 30, 99), (12, 21, 50))
    owner.execute("UPDATE rooms SET last_rejected_at = now() + interval '1 day'")
    (room,) = resident.get("/api/rooms").json()["items"]
    assert (room["status"], room["latest"]["temperature"]) == ("silent", 21)


@pytest.mark.parametrize(("ahead", "counts"), [(290, True), (310, False)])
def test_clocks_may_differ_by_five_minutes(resident, owner, ahead, counts):
    """For the latest reading, the chart and the warning. More than that is a wrong clock."""
    add_readings(owner, "bathroom", (1, 21, 50))
    time = datetime.now(UTC) + timedelta(seconds=ahead)
    owner.execute("INSERT INTO readings VALUES (1, %s, 30, 99, 87, -66)", [time])
    owner.execute("UPDATE rooms SET last_rejected_at = %s", [time])
    (room,) = resident.get("/api/rooms").json()["items"]
    assert room["latest"]["temperature"] == (30 if counts else 21)
    assert room["status"] == ("suspicious" if counts else "ok")
    points = resident.get("/api/rooms/1/history?range=30d").json()["points"]
    assert max(point["temperature_max"] for point in points) <= (30 if counts else 21)


def test_readings_that_were_marked_as_wrong_are_shown_nowhere(resident, owner, worker_db):
    """This goes through everything that reads readings."""

    def answers():
        # What belongs to the moment of the question is not the same twice.
        ticket = resident.get("/api/tickets/1").json()
        return [
            resident.get("/api/rooms").json()["items"],
            *(resident.get(f"/api/rooms/1/history?range={name}").json()["points"]
              for name in ("24h", "7d", "30d")),
            {name: ticket[name] for name in ("status", "details", "opened_at")},
        ]  # fmt: skip

    add_readings(owner, "bathroom", *((minute, 21, 70) for minute in range(100, 20, -1)))
    owner.execute("UPDATE rooms SET humidity_checked_until = now() - interval '1 day'")
    humidity_check.check_all(worker_db)
    before = answers()
    assert before[0][0]["status"] == "silent"
    assert before[4]["details"]["highest_humidity"] == 70
    owner.execute(  # newer, older and in between, and also in the future
        "INSERT INTO readings SELECT 1, now() - n * interval '30 seconds', 40, 99, 1, -1, true "
        "FROM generate_series(-20, 260) AS n ON CONFLICT DO NOTHING"
    )
    humidity_check.check_all(worker_db)
    assert answers() == before
    assert ReadingStore(worker_db).rooms_behind(datetime.now(UTC)) == 0
    # A ticket neither closes nor gets a new highest value by them, whoever closes it.
    closing = {"version": resident.get("/api/tickets/1").json()["version"], "status": "closed"}
    assert resident.patch("/api/tickets/1", closing).json()["details"]["highest_humidity"] == 70


def test_a_real_reading_replaces_a_marked_one(resident, owner, worker_db):
    add_readings(owner, "bathroom", (1, 40, 99))
    owner.execute("UPDATE readings SET clock_was_wrong = true")
    (room,) = resident.get("/api/rooms").json()["items"]
    assert (room["status"], room["latest"]) == ("no_data", None)
    (time,) = owner.execute("SELECT measured_at FROM readings").fetchone()
    ReadingStore(worker_db).save(
        [Reading("bathroom", time, 21.5, 45.0, 50, -70)], now=datetime.now(UTC)
    )
    (room,) = resident.get("/api/rooms").json()["items"]
    assert room["status"] == "ok"
    del room["latest"]["measured_at"]
    assert room["latest"] == {"temperature": 21.5, "humidity": 45.0, "battery": 50, "rssi": -70}
    points = resident.get("/api/rooms/1/history?range=24h").json()["points"]
    assert [point["temperature"] for point in points] == [21.5]


@pytest.mark.parametrize(
    ("latest", "rejected", "status"),
    [
        (1, 0, "suspicious"),
        (1, 9.9, "suspicious"),
        (1, 10, "ok"),
        (10, 9.9, "suspicious"),  # before "silent"
        (10, 10, "silent"),
        (None, 9.9, "suspicious"),  # before "no_data"
        (None, 10, "no_data"),
    ],
)
def test_room_with_rejected_readings(resident, owner, latest, rejected, status):
    """Both numbers are minutes ago."""
    add_readings(owner, "bedroom", *([(latest, 21.5, 45)] if latest else []))
    add_readings(owner, "kitchen", (1, 20, 50))
    owner.execute(
        "UPDATE rooms SET last_rejected_at = now() - %s * interval '1 minute' "
        "WHERE name = 'bedroom'",
        [rejected],
    )
    bedroom, kitchen = resident.get("/api/rooms").json()["items"]
    assert bedroom["status"] == status
    assert kitchen["status"] == "ok"  # the other rooms are not affected
    # The latest accepted reading stays visible.
    assert (bedroom["latest"] and bedroom["latest"]["temperature"]) == (latest and 21.5)


def test_message_about_rejected_readings_makes_a_room_suspicious(resident, worker_db):
    """From the message of the collector to the answer of the API."""
    now = datetime.now(UTC)
    message = json.dumps({"time": now.isoformat(), "room": "bedroom", "reason": "address"})
    rejection = parse_rejection(message.encode())
    ReadingStore(worker_db).save([rejection], now=datetime.now(UTC))
    (room,) = resident.get("/api/rooms").json()["items"]
    assert (room["name"], room["status"], room["latest"]) == ("bedroom", "suspicious", None)


def test_without_rooms(resident):
    body = resident.get("/api/rooms").json()
    assert body["items"] == []
    assert body["server_time"].endswith("Z")


@pytest.mark.parametrize(
    ("range", "count", "step"), [("24h", 288, 300), ("7d", 336, 1800), ("30d", 360, 7200)]
)
def test_history_covers_the_range_up_to_now(resident, owner, range, count, step):
    add_readings(owner, "bathroom")
    owner.execute(
        "INSERT INTO readings SELECT 1, now() - n * interval '5 minutes', 20, 50, 87, -66 "
        "FROM generate_series(0, 9000) AS n"
    )
    body = resident.get(f"/api/rooms/1/history?range={range}").json()
    start, end = (datetime.fromisoformat(body[name]) for name in ("from", "to"))
    assert (body["range"], body["step_seconds"], len(body["points"])) == (range, step, count)
    assert end - start == timedelta(seconds=step * count)
    assert start.timestamp() % step == 0
    assert (
        timedelta(0) < end - datetime.now(UTC) + timedelta(seconds=5) <= timedelta(seconds=step + 5)
    )
    times = [datetime.fromisoformat(point["time"]) for point in body["points"]]
    assert times == [start + timedelta(seconds=step * n) for n in numbers(count)]


def test_steps_without_readings_are_left_out(owner):
    owner.execute("INSERT INTO rooms (name) VALUES ('bathroom'), ('bedroom')")

    def add(room, time, temperature, humidity):
        owner.execute(
            "INSERT INTO readings VALUES (%s, %s, %s, %s, 87, -66)",
            [room, f"2030-01-01T{time}Z", temperature, humidity],
        )

    add(1, "11:59:59", 99, 99)  # before the start
    add(1, "12:00:00", 20, 40)
    add(1, "12:04:59.9", 21.1, 40.1)
    add(1, "12:15:00", -5.5, 60)
    add(1, "12:20:00", 99, 99)  # the end does not belong to it
    add(2, "12:05:00", 99, 99)  # another room
    start = datetime(2030, 1, 1, 12, tzinfo=UTC)
    points = rooms.history(owner, 1, timedelta(minutes=5), start, start + timedelta(minutes=20))
    assert [list(point.values()) for point in points] == [
        [start, 20.6, 20.0, 21.1, 40.1, 40.0, 40.1],
        [start + timedelta(minutes=15), -5.5, -5.5, -5.5, 60.0, 60.0, 60.0],
    ]


@pytest.mark.parametrize(
    ("now", "start", "end"),
    [
        ("12:00:00", "12:05", "12:05"),
        ("12:04:59", "12:05", "12:05"),
        ("12:05:00", "12:10", "12:10"),
    ],
)
def test_the_running_step_is_included(now, start, end):
    found = rooms.period(rooms.RANGES["24h"], datetime.fromisoformat(f"2030-01-02T{now}Z"))
    assert [time.isoformat()[:16] for time in found] == [f"2030-01-01T{start}", f"2030-01-02T{end}"]


def test_steps_are_the_same_in_every_time_zone(owner):
    start = datetime(2030, 7, 1, tzinfo=UTC)
    owner.execute("INSERT INTO rooms (name) VALUES ('bathroom')")
    owner.execute("INSERT INTO readings VALUES (1, '2030-07-01T01:30Z', 20, 50, 87, -66)")
    for zone in ("UTC", "Asia/Kolkata", "America/St_Johns"):
        owner.execute(f"SET timezone = '{zone}'")
        (point,) = rooms.history(owner, 1, timedelta(hours=2), start, start + timedelta(days=1))
        assert point["time"] == start


def test_wrong_history_requests(resident, owner):
    add_readings(owner, "bathroom", (1, 20, 50))
    for query, code in (("?range=1y", "invalid"), ("?range=", "invalid"), ("", "required")):
        answer = resident.get(f"/api/rooms/1/history{query}")
        assert problem(answer) == (422, "invalid")
        assert answer.json()["error"]["fields"] == {"range": code}
    for room in ("2", "0", "x", "9" * 30):
        assert problem(resident.get(f"/api/rooms/{room}/history?range=24h")) == (404, "not_found")
