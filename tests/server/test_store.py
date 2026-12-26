from datetime import UTC, datetime, timedelta
from decimal import Decimal

import psycopg
import pytest

from home_control_room.server.readings import HeatingReading, LightReading, Reading, Rejection
from home_control_room.server.store import ReadingStore

START = datetime(2030, 1, 1, tzinfo=UTC)


def reading(minute, room="bedroom", temperature=20.5):
    return Reading(room, START + timedelta(minutes=minute), temperature, 49.9, 87, -61)


def count(connection):
    return connection.execute("SELECT count(*) FROM readings").fetchone()[0]


@pytest.fixture
def store(worker_db):
    return ReadingStore(worker_db)


def test_first_reading_creates_the_room(store, worker_db):
    store.save([reading(0), reading(0, room="Küche", temperature=-5.3), reading(1)])
    store.save([reading(2)])
    assert worker_db.execute("SELECT name FROM rooms ORDER BY id").fetchall() == [
        ("bedroom",),
        ("Küche",),
    ]
    rows = worker_db.execute(
        "SELECT name, measured_at, temperature, humidity, battery, rssi "
        "FROM readings JOIN rooms ON rooms.id = room_id ORDER BY measured_at, name"
    ).fetchall()
    assert len(rows) == 4
    assert rows[0] == ("Küche", START, Decimal("-5.3"), Decimal("49.9"), 87, -61)


def test_same_reading_is_stored_once_and_the_first_one_wins(store, worker_db):
    store.save([reading(0), reading(0)])
    store.save([reading(0, temperature=99.0), reading(1)])
    assert worker_db.execute(
        "SELECT temperature FROM readings ORDER BY measured_at"
    ).fetchall() == [
        (Decimal("20.5"),),
        (Decimal("20.5"),),
    ]


def last_rejections(connection):
    return dict(connection.execute("SELECT name, last_rejected_at FROM rooms").fetchall())


def test_rejection_is_noted_for_its_room(store, worker_db):
    earlier = datetime.now(UTC) - timedelta(days=1)
    later = earlier + timedelta(minutes=5)
    store.save([reading(0), reading(0, room="attic")])
    assert last_rejections(worker_db) == {"bedroom": None, "attic": None}
    # Together with readings, in the wrong order, and twice.
    messages = [Rejection("bedroom", later), Rejection("bedroom", earlier), reading(1)]
    store.save(messages)
    store.save(messages)
    assert last_rejections(worker_db) == {"bedroom": later, "attic": None}
    assert count(worker_db) == 3


def test_an_older_rejection_never_replaces_a_newer_one(store, worker_db):
    """Also if the newer one seems to be from the future, because the clock is wrong now."""
    newer = datetime.now(UTC) + timedelta(days=3)
    store.save([Rejection("bedroom", newer)])
    store.save([Rejection("bedroom", newer - timedelta(days=3))])
    assert last_rejections(worker_db) == {"bedroom": newer}


def test_a_real_reading_replaces_a_marked_one_completely(store, worker_db):
    rows = "SELECT temperature::float8, battery, clock_was_wrong FROM readings ORDER BY room_id"
    store.save([reading(0, temperature=1.0), reading(0, room="attic", temperature=2.0)])
    worker_db.execute("UPDATE readings SET clock_was_wrong = true")
    real = Reading("bedroom", START, 20.5, 49.9, 50, -61)
    store.save([real, reading(1, room="attic")])
    assert worker_db.execute(rows).fetchall() == [
        (20.5, 50, False), (2.0, 87, True), (20.5, 87, False),
    ]  # fmt: skip
    store.save([reading(0, temperature=3.0)])  # now the first one wins again
    assert worker_db.execute(rows).fetchall()[0] == (20.5, 50, False)


def test_rejection_creates_a_room_without_readings(store, worker_db):
    store.save([Rejection("attic", START)])
    assert last_rejections(worker_db) == {"attic": START}
    assert count(worker_db) == 0


def test_all_or_nothing(store, worker_db):
    with pytest.raises(psycopg.errors.CheckViolation):
        store.save([reading(0), Reading("bedroom", START, 20.5, 101.0, 87, -61)])
    assert count(worker_db) == 0
    assert worker_db.execute("SELECT count(*) FROM rooms").fetchone() == (0,)


@pytest.mark.parametrize(
    "bad",
    [
        Reading("bedroom", START, float("nan"), 50, 50, -60),
        Reading("bedroom", START, 20, float("nan"), 50, -60),
        Reading("bedroom", START, 20, 50, 200, -60),
        Reading("bedroom", START, 20, 50, 50, 100_000),
        Reading("", START, 20, 50, 50, -60),
        Reading("a\0b", START, 20, 50, 50, -60),
    ],
)
def test_bad_values_give_errors_that_the_worker_does_not_repeat(store, bad):
    with pytest.raises((psycopg.DataError, psycopg.IntegrityError)):
        store.save([bad])
    store.check()  # the connection still works


def test_old_readings_are_deleted_in_batches(store, worker_db):
    store.save([reading(minute, room) for minute in range(10) for room in ("bedroom", "attic")])
    worker_db.execute(
        "UPDATE rooms SET humidity_checked_until = %s", [START + timedelta(minutes=9)]
    )
    limit = START + timedelta(minutes=5)
    numbers = []
    while deleted := store.delete_older_than(limit, batch=2):
        numbers.append(deleted)
    assert numbers == [4, 4, 2]  # two per room, and one per room at the end
    assert count(worker_db) == 10
    assert worker_db.execute("SELECT min(measured_at) FROM readings").fetchone() == (limit,)


def test_readings_that_were_not_checked_are_not_deleted(store, worker_db):
    limit = START + timedelta(days=1)
    newest = 24 * 60 + 720 + 249
    minutes = [0, 1, newest]
    for room, checked in (("done", newest), ("behind", 1), ("silent", 3000)):
        store.save([reading(minute, room) for minute in minutes])
        worker_db.execute(
            "UPDATE rooms SET humidity_checked_until = %s WHERE name = %s",
            [START + timedelta(minutes=checked), room],
        )
    assert store.delete_older_than(limit) == 4
    assert store.delete_older_than(limit) == 0
    rooms = "SELECT name, count(*) FROM readings JOIN rooms ON rooms.id = room_id GROUP BY name"
    # The check of the last reading of `behind` can need others from 970 minutes before.
    assert dict(worker_db.execute(rooms).fetchall()) == {"done": 1, "behind": 3, "silent": 1}
    assert store.rooms_behind(limit) == 1
    worker_db.execute("UPDATE rooms SET humidity_checked_until = %s", [limit + timedelta(days=1)])
    assert store.rooms_behind(limit) == 0
    assert store.delete_older_than(limit) == 2


def test_deleting_uses_the_primary_key(store, owner):
    """Without it, each batch would read the whole table."""
    from home_control_room.server import store as store_module

    store.save([reading(minute) for minute in range(3000)])
    owner.execute("ANALYZE")
    plan = owner.execute(
        "EXPLAIN " + store_module._DELETE_OLD,
        {"limit": START, "look_back": timedelta(hours=17), "batch": 1000},
    ).fetchall()
    text = "\n".join(line for (line,) in plan)
    assert "readings_pkey" in text
    assert "Seq Scan on readings" not in text


# Heating


def heating(minute, room="bedroom", temperature=19.5, position=35):
    return HeatingReading(room, START + timedelta(minutes=minute), temperature, 21.0, position)


def heating_rows(connection):
    return connection.execute(
        "SELECT name, measured_at, temperature::float8, target_temperature::float8, "
        "valve_position, clock_was_wrong FROM heating_readings JOIN rooms ON rooms.id = room_id "
        "ORDER BY name, measured_at"
    ).fetchall()


def test_heating_shares_the_rooms_with_the_sensors(store, worker_db):
    store.save([reading(0), heating(0), heating(0, room="attic", position=None)])
    assert heating_rows(worker_db) == [
        ("attic", START, 19.5, 21.0, None, False),
        ("bedroom", START, 19.5, 21.0, 35, False),
    ]
    assert worker_db.execute("SELECT count(*) FROM rooms").fetchone() == (2,)
    assert count(worker_db) == 1


def test_the_same_heating_is_stored_once(store, worker_db):
    store.save([heating(0), heating(0, temperature=5)])
    store.save([heating(0, temperature=6)])
    assert [row[2] for row in heating_rows(worker_db)] == [19.5]


def test_real_heating_replaces_a_marked_one(store, worker_db):
    store.save([heating(0, temperature=1), heating(1, temperature=2)])
    worker_db.execute("UPDATE heating_readings SET clock_was_wrong = true")
    store.save([heating(0)])
    assert [row[2:] for row in heating_rows(worker_db)] == [
        (19.5, 21.0, 35, False),
        (2.0, 21.0, 35, True),
    ]


@pytest.mark.parametrize("position", [-1, 101])
def test_the_database_refuses_impossible_heating(store, worker_db, position):
    with pytest.raises(psycopg.errors.CheckViolation):
        store.save([reading(0), heating(0, position=position)])
    assert count(worker_db) == 0


def test_old_heating_is_deleted_in_batches_also_without_a_humidity_check(store, worker_db):
    rooms = ("bedroom", "attic")
    store.save([kind(minute, room) for minute in range(10) for room in rooms
                for kind in (reading, heating)])  # fmt: skip
    worker_db.execute("UPDATE rooms SET humidity_checked_until = %s", [START])
    limit = START + timedelta(minutes=5)
    numbers = []
    while deleted := store.delete_older_than(limit, batch=2):
        numbers.append(deleted)
    assert numbers == [4, 4, 2]
    assert min(row[1] for row in heating_rows(worker_db)) == limit
    assert len(heating_rows(worker_db)) == 10
    assert count(worker_db) == 20  # the readings of the sensors wait for their check


def test_heating_from_the_future_is_marked(store, worker_db):
    store.save([heating(minute) for minute in (0, 5, 6, 500_000)])
    assert store.forget_wrong_times(START) == 2
    assert [row[-1] for row in heating_rows(worker_db)] == [False, False, True, True]
    assert store.forget_wrong_times(START) == 0


def test_heating_and_readings_are_marked_together(store, worker_db, owner):
    store.save([reading(60), heating(60)])
    owner.execute("REVOKE UPDATE (clock_was_wrong) ON heating_readings FROM hcr_worker")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        store.forget_wrong_times(START)
    wrong = "SELECT count(*) FROM readings WHERE clock_was_wrong"
    assert worker_db.execute(wrong).fetchone() == (0,)


# Lights

ON, OFF, UNREACHABLE = (True, True, 60), (True, False, None), (False, None, None)


def light(minute, state=ON, *, room="bedroom", name="Ceiling"):
    return LightReading(room, name, START + timedelta(minutes=minute), *state)


def light_rows(connection, name="Ceiling"):
    """The first and last minute of each row, and its state."""
    rows = connection.execute(
        "SELECT changed_at, confirmed_at, is_reachable, is_on, brightness FROM light_states "
        "WHERE light = %s ORDER BY room_id, changed_at",
        [name],
    )
    return [
        (
            (first - START) / timedelta(minutes=1),
            (last - START) / timedelta(minutes=1),
            tuple(state),
        )
        for first, last, *state in rows
    ]


def test_a_light_gets_a_new_row_only_when_it_changes(store, worker_db):
    states = [ON, ON, ON, OFF, OFF, UNREACHABLE, UNREACHABLE, OFF, ON]
    store.save([light(minute, state) for minute, state in enumerate(states)])
    store.save([light(9), light(10, (True, True, 61)), light(11, (True, True, None))])
    store.save([light(12, (True, True, None))])
    assert light_rows(worker_db) == [
        (0, 2, ON),
        (3, 4, OFF),
        (5, 6, UNREACHABLE),
        (7, 7, OFF),
        (8, 9, ON),
        (10, 10, (True, True, 61)),
        (11, 12, (True, True, None)),
    ]


def test_lights_with_the_same_name_in_two_rooms_are_two_lights(store, worker_db):
    store.save([light(0), light(0, OFF, room="attic"), light(0, name="Mirror")])
    store.save([light(1), light(1, OFF, room="attic"), light(1, OFF, name="Mirror"), reading(1)])
    assert light_rows(worker_db) == [(0, 1, ON), (0, 1, OFF)]
    assert light_rows(worker_db, "Mirror") == [(0, 0, ON), (1, 1, OFF)]
    assert worker_db.execute("SELECT count(*) FROM rooms").fetchone() == (2,)


def test_messages_that_come_twice_change_nothing(store, worker_db):
    messages = [light(0), light(1), light(2, OFF), light(3), light(4)]
    store.save(messages)
    rows = light_rows(worker_db)
    assert rows == [(0, 1, ON), (2, 2, OFF), (3, 4, ON)]
    for again in (messages, messages[2:], messages[:2], messages[1:2]):
        store.save(again)
        assert light_rows(worker_db) == rows


def test_nobody_knows_the_state_during_a_longer_pause(store, worker_db):
    store.save([light(0), light(10), light(20.1)])
    assert light_rows(worker_db) == [(0, 10, ON), (20.1, 20.1, ON)]


def test_a_wrong_clock_does_not_stop_the_right_states(store, worker_db):
    """For an hour, both kinds of rows exist. Then those from the future go away."""
    store.save([light(0), light(1)])
    store.save([light(500_000), light(500_001)])
    store.save([light(2), light(3, OFF), light(4, OFF)])
    right = [(0, 2, ON), (3, 4, OFF)]
    assert light_rows(worker_db) == [*right, (500_000, 500_001, ON)]
    assert store.forget_wrong_times(START) == 1
    assert light_rows(worker_db) == right
    assert store.forget_wrong_times(START) == 0


@pytest.mark.parametrize(
    "state",
    [
        (True, None, None),
        (False, True, None),
        (False, None, 60),
        (True, False, 60),
        (True, True, 0),
        (True, True, 101),
    ],
)
def test_the_database_refuses_impossible_lights(store, worker_db, state):
    with pytest.raises(psycopg.errors.CheckViolation):
        store.save([reading(0), light(0, state)])
    assert count(worker_db) == 0


def test_old_states_of_lights_are_deleted_in_batches(store, worker_db):
    """But never one that is still confirmed, however long the light has been on."""
    store.save([light(minute, ON if minute % 2 else OFF) for minute in range(5)])
    store.save([light(minute, name="Mirror") for minute in range(10)])
    limit = START + timedelta(minutes=5)
    numbers = []
    while deleted := store.delete_older_than(limit, batch=2):
        numbers.append(deleted)
    assert numbers == [2, 2, 1]
    assert light_rows(worker_db) == []
    assert light_rows(worker_db, "Mirror") == [(0, 9, ON)]
