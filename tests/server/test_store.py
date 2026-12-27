import dataclasses
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import psycopg
import pytest

from home_control_room.server.readings import (
    HeatingReading,
    LightReading,
    Reading,
    Rejection,
    WrongTimes,
)
from home_control_room.server.store import ReadingStore

START = datetime(2030, 1, 1, tzinfo=UTC)


def reading(minute, room="bedroom", temperature=20.5):
    return Reading(room, START + timedelta(minutes=minute), temperature, 49.9, 87, -61)


def count(connection):
    return connection.execute("SELECT count(*) FROM readings").fetchone()[0]


@pytest.fixture
def store(worker_db):
    return ReadingStore(worker_db)


@pytest.fixture
def save(store):
    """Store messages at a time that is later than all of them, or at another one."""

    def save(messages, *, minute=60 * 24 * 7, wrong_times=None):
        store.save(messages, now=START + timedelta(minutes=minute), wrong_times=wrong_times)

    return save


def test_first_reading_creates_the_room(save, worker_db):
    save([reading(0), reading(0, room="Küche", temperature=-5.3), reading(1)])
    save([reading(2)])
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


def sensors(connection):
    return dict(connection.execute("SELECT name, had_sensor FROM rooms").fetchall())


def test_a_room_remembers_that_it_had_a_sensor(save, worker_db):
    save([heating(0), heating(0, room="attic"), heating(0, room="hall")])
    assert sensors(worker_db) == {"bedroom": False, "attic": False, "hall": False}
    save([Rejection("attic", START), reading(0, room="cellar"), heating(1)])
    save([reading(0)])
    assert sensors(worker_db) == {"bedroom": True, "attic": True, "cellar": True, "hall": False}


def test_the_sensor_of_a_room_is_noted_together_with_the_reading(save, worker_db):
    save([heating(0)])
    with pytest.raises(psycopg.errors.CheckViolation):
        save([reading(0, temperature=101)])
    assert sensors(worker_db) == {"bedroom": False}


def test_a_room_with_a_sensor_is_not_changed_again(save, worker_db):
    save([reading(0)])
    version = "SELECT xmin, ctid FROM rooms"
    before = worker_db.execute(version).fetchone()
    save([reading(1), heating(1)])
    assert count(worker_db) == 2
    assert worker_db.execute(version).fetchone() == before


def test_the_first_reading_of_a_sensor_does_not_wait_for_a_lock(save, worker_db, owner):
    save([heating(0), heating(0, room="attic")])
    worker_db.execute("SET lock_timeout = '100ms'")
    with owner.transaction():
        owner.execute("SELECT FROM rooms WHERE name = 'bedroom' FOR NO KEY UPDATE")
        save([reading(0), reading(0, room="attic"), reading(0, room="hall")])
    assert count(worker_db) == 3
    assert sensors(worker_db) == {"bedroom": False, "attic": True, "hall": True}
    save([reading(1)])
    assert sensors(worker_db) == {"bedroom": True, "attic": True, "hall": True}


def test_the_only_message_of_a_sensor_is_noted_after_a_lock(store, save, worker_db, owner):
    save([heating(0), heating(0, room="attic"), heating(0, room="hall")])
    owner.execute("UPDATE rooms SET last_rejected_at = %s WHERE name = 'attic'", [START])
    worker_db.execute("SET lock_timeout = '100ms'")
    with owner.transaction():
        owner.execute("SELECT FROM rooms WHERE name = 'bedroom' FOR NO KEY UPDATE")
        save([reading(0)])
        assert len(store.rooms()) == 3  # this does not wait either
        assert sensors(worker_db) == {"bedroom": False, "attic": True, "hall": False}
        # Until it is noted, the reading is the only sign of the sensor.
        owner.execute("UPDATE rooms SET humidity_checked_until = %s", [START + timedelta(days=99)])
    assert store.delete_older_than(START + timedelta(minutes=1)) == 3  # only the heating
    assert count(worker_db) == 1
    store.rooms()
    assert sensors(worker_db) == {"bedroom": True, "attic": True, "hall": False}
    assert store.delete_older_than(START + timedelta(minutes=1)) == 1


def test_same_reading_is_stored_once_and_the_first_one_wins(save, worker_db):
    save([reading(0), reading(0)])
    save([reading(0, temperature=99.0), reading(1)])
    assert worker_db.execute(
        "SELECT temperature FROM readings ORDER BY measured_at"
    ).fetchall() == [
        (Decimal("20.5"),),
        (Decimal("20.5"),),
    ]


def last_rejections(connection):
    return dict(connection.execute("SELECT name, last_rejected_at FROM rooms").fetchall())


def test_rejection_is_noted_for_its_room(save, worker_db):
    earlier = datetime.now(UTC) - timedelta(days=1)
    later = earlier + timedelta(minutes=5)
    save([reading(0), reading(0, room="attic")])
    assert last_rejections(worker_db) == {"bedroom": None, "attic": None}
    # Together with readings, in the wrong order, and twice.
    messages = [Rejection("bedroom", later), Rejection("bedroom", earlier), reading(1)]
    save(messages)
    save(messages)
    assert last_rejections(worker_db) == {"bedroom": later, "attic": None}
    assert count(worker_db) == 3


def test_an_older_rejection_never_replaces_a_newer_one(save, worker_db):
    """Also if the newer one seems to be from the future, because the clock is wrong now."""
    newer = datetime.now(UTC) + timedelta(days=3)
    save([Rejection("bedroom", newer)])
    save([Rejection("bedroom", newer - timedelta(days=3))])
    assert last_rejections(worker_db) == {"bedroom": newer}


def test_a_real_reading_replaces_a_marked_one_completely(save, worker_db):
    rows = "SELECT temperature::float8, battery, clock_was_wrong FROM readings ORDER BY room_id"
    save([reading(0, temperature=1.0), reading(0, room="attic", temperature=2.0)])
    worker_db.execute("UPDATE readings SET clock_was_wrong = true")
    real = Reading("bedroom", START, 20.5, 49.9, 50, -61)
    save([real, reading(1, room="attic")])
    assert worker_db.execute(rows).fetchall() == [
        (20.5, 50, False), (2.0, 87, True), (20.5, 87, False),
    ]  # fmt: skip
    save([reading(0, temperature=3.0)])  # now the first one wins again
    assert worker_db.execute(rows).fetchall()[0] == (20.5, 50, False)


MARKED = "SELECT temperature::float8, clock_was_wrong FROM readings ORDER BY room_id, measured_at"


@pytest.mark.parametrize("minute", [-60, 60])
def test_the_same_message_again_never_removes_the_mark(save, worker_db, minute):
    """Also if it comes when that time is there. The database rounds the values."""
    message = reading(0, temperature=20.123)
    save([message, reading(1)])
    worker_db.execute("UPDATE readings SET clock_was_wrong = true")
    save([message, reading(1), message], minute=minute)
    save([message], minute=minute, wrong_times=WrongTimes(START - timedelta(days=1)))
    assert worker_db.execute(MARKED).fetchall() == [(20.1, True), (20.5, True)]


@pytest.mark.parametrize(
    "change", [{"temperature": 21.5}, {"humidity": 50.0}, {"battery": 86}, {"rssi": -60}]
)
def test_only_a_reading_that_can_be_real_replaces_a_marked_one(save, worker_db, change):
    save([reading(0)])
    worker_db.execute("UPDATE readings SET clock_was_wrong = true")
    other = dataclasses.replace(reading(0), **change)
    marks = "SELECT clock_was_wrong FROM readings"
    save([other], minute=-5.01)
    assert worker_db.execute(marks).fetchall() == [(True,)]
    save([other], minute=-5)
    assert worker_db.execute(marks).fetchall() == [(False,)]


def test_a_real_reading_also_replaces_one_that_is_not_marked_yet(save, worker_db):
    """The marking failed, and in the meantime the wrong time has come."""
    wrong = [reading(minute, room) for room in ("bedroom", "attic") for minute in (3, 7, 8)]
    save(wrong)
    ahead = "UPDATE rooms SET humidity_checked_until = %s WHERE name = 'attic'"
    worker_db.execute(ahead, [START + timedelta(minutes=9)])  # it has seen the wrong time
    wrong_times = WrongTimes(START)
    real = [reading(minute, room, 1.0) for room in ("bedroom", "attic") for minute in (3, 7)]
    save([*real, *wrong], minute=9, wrong_times=wrong_times)
    save([reading(7, temperature=2.0)], minute=9, wrong_times=wrong_times)  # the first one wins
    temperatures = [temperature for temperature, _ in worker_db.execute(MARKED)]
    assert temperatures == [20.5, 1.0, 20.5, 1.0, 1.0, 20.5]
    assert list(wrong_times.readings.values()) == real[1:]  # and not what was there before


def test_what_was_stored_is_remembered_also_if_nobody_knows_whether_it_was(save, worker_db):
    wrong_times = WrongTimes(START)
    save([reading(7)])
    refused = Reading("bedroom", START, 20.5, 101.0, 87, -61)
    messages = [reading(7, temperature=1.0), Rejection("bedroom", START)]
    with pytest.raises(psycopg.errors.CheckViolation):  # nothing is stored
        save([*messages, refused], wrong_times=wrong_times)
    assert worker_db.execute(MARKED).fetchall() == [(20.5, False)]
    save(messages, wrong_times=wrong_times)
    assert worker_db.execute(MARKED).fetchall() == [(1.0, False)]
    assert list(wrong_times.readings.values()) == messages[:1]
    assert wrong_times.rejections == {"bedroom": START}


def test_rejection_creates_a_room_without_readings(save, worker_db):
    save([Rejection("attic", START)])
    assert last_rejections(worker_db) == {"attic": START}
    assert count(worker_db) == 0


def test_all_or_nothing(save, worker_db):
    with pytest.raises(psycopg.errors.CheckViolation):
        save([reading(0), Reading("bedroom", START, 20.5, 101.0, 87, -61)])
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
def test_bad_values_give_errors_that_the_worker_does_not_repeat(store, save, bad):
    with pytest.raises((psycopg.DataError, psycopg.IntegrityError)):
        save([bad])
    store.check()  # the connection still works


def test_old_readings_are_deleted_in_batches(store, save, worker_db):
    save([reading(minute, room) for minute in range(10) for room in ("bedroom", "attic")])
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


def test_readings_that_were_not_checked_are_not_deleted(store, save, worker_db):
    limit = START + timedelta(days=1)
    newest = 24 * 60 + 720 + 249
    minutes = [0, 1, newest]
    for room, checked in (("done", newest), ("behind", 1), ("silent", 3000)):
        save([reading(minute, room) for minute in minutes])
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


def test_deleting_uses_the_primary_key(save, owner):
    """Without it, each batch would read the whole table."""
    from home_control_room.server import store as store_module

    save([reading(minute) for minute in range(3000)])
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


def test_heating_shares_the_rooms_with_the_sensors(save, worker_db):
    save([reading(0), heating(0), heating(0, room="attic", position=None)])
    assert heating_rows(worker_db) == [
        ("attic", START, 19.5, 21.0, None, False),
        ("bedroom", START, 19.5, 21.0, 35, False),
    ]
    assert worker_db.execute("SELECT count(*) FROM rooms").fetchone() == (2,)
    assert count(worker_db) == 1


def test_the_same_heating_is_stored_once(save, worker_db):
    save([heating(0), heating(0, temperature=5)])
    save([heating(0, temperature=6)])
    assert [row[2] for row in heating_rows(worker_db)] == [19.5]


@pytest.mark.parametrize("position", [35, None])
@pytest.mark.parametrize("minute", [-60, 60])
def test_the_same_heating_again_never_removes_the_mark(save, worker_db, minute, position):
    """Also if it comes when that time is there. The database rounds the values."""
    message = heating(0, temperature=20.123, position=position)
    save([message])
    worker_db.execute("UPDATE heating_readings SET clock_was_wrong = true")
    save([message, message], minute=minute)
    save([message], minute=minute, wrong_times=WrongTimes(START - timedelta(days=1)))
    assert [row[2:] for row in heating_rows(worker_db)] == [(20.1, 21.0, position, True)]


@pytest.mark.parametrize(
    "change", [{"temperature": 21.5}, {"target_temperature": 20.0}, {"valve_position": None}]
)
def test_only_heating_that_can_be_real_replaces_a_marked_one(save, worker_db, change):
    save([heating(0)])
    worker_db.execute("UPDATE heating_readings SET clock_was_wrong = true")
    other = dataclasses.replace(heating(0), **change)
    save([other], minute=-0.01)
    assert [row[-1] for row in heating_rows(worker_db)] == [True]
    save([other], minute=0)
    assert [row[-1] for row in heating_rows(worker_db)] == [False]


def test_real_heating_also_replaces_what_is_not_marked_yet(store, save, worker_db):
    """The marking failed, and in the meantime the wrong time has come. What was stored since the
    clock can be trusted keeps its value and gets no mark, also if the marking works much later."""
    wrong = [heating(minute) for minute in (0, 2, 7, 8)]
    save(wrong)
    wrong_times = WrongTimes(START)
    real = [
        heating(0, temperature=1.0),  # the one before was right, and it was the first one
        heating(2, temperature=1.0, position=None),
        heating(7, temperature=1.0),
        heating(9),
    ]
    save([*real, *wrong], minute=9, wrong_times=wrong_times)
    save([heating(7, temperature=2.0)], minute=9, wrong_times=wrong_times)  # the first one wins
    assert list(wrong_times.heating.values()) == real[1:]  # and not what was there before
    save([reading(8)], minute=9, wrong_times=wrong_times)  # this is something else
    assert store.forget_wrong_times(wrong_times) == 1
    assert [(row[2], row[-1]) for row in heating_rows(worker_db)] == [
        (19.5, False), (1.0, False), (1.0, False), (19.5, True), (19.5, False),
    ]  # fmt: skip


def test_real_heating_replaces_a_marked_one(save, worker_db):
    save([heating(0, temperature=1), heating(1, temperature=2)])
    worker_db.execute("UPDATE heating_readings SET clock_was_wrong = true")
    save([heating(0)])
    assert [row[2:] for row in heating_rows(worker_db)] == [
        (19.5, 21.0, 35, False),
        (2.0, 21.0, 35, True),
    ]


@pytest.mark.parametrize(
    "change",
    [
        {"valve_position": -1},
        {"valve_position": 101},
        {"target_temperature": 4.9},
        {"target_temperature": 30.1},
    ],
)
def test_the_database_refuses_impossible_heating(save, worker_db, change):
    with pytest.raises(psycopg.errors.CheckViolation):
        save([reading(0), dataclasses.replace(heating(0), **change)])
    assert count(worker_db) == 0


def test_the_database_accepts_every_target_that_is_possible(save, worker_db):
    targets = [5, 30, None]
    save([dataclasses.replace(heating(n), target_temperature=t) for n, t in enumerate(targets)])
    assert [row[3] for row in heating_rows(worker_db)] == targets


def test_old_heating_is_deleted_in_batches_also_without_a_humidity_check(store, save, worker_db):
    rooms = ("bedroom", "attic")
    save([kind(minute, room) for minute in range(10) for room in rooms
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


def test_heating_from_the_future_is_marked(store, save, worker_db):
    """Also in the next 5 minutes, because its clock is never a little ahead of ours."""
    save([heating(minute) for minute in (-1, 0, 1, 500_000)])
    assert store.forget_wrong_times(WrongTimes(START)) == 2
    assert [row[-1] for row in heating_rows(worker_db)] == [False, False, True, True]
    assert store.forget_wrong_times(WrongTimes(START)) == 0


def test_heating_and_readings_are_marked_together(store, save, worker_db, owner):
    save([reading(60), heating(60)])
    owner.execute("REVOKE UPDATE (clock_was_wrong) ON heating_readings FROM hcr_worker")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        store.forget_wrong_times(WrongTimes(START))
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


def test_a_light_gets_a_new_row_only_when_it_changes(save, worker_db):
    states = [ON, ON, ON, OFF, OFF, UNREACHABLE, UNREACHABLE, OFF, ON]
    save([light(minute, state) for minute, state in enumerate(states)])
    save([light(9), light(10, (True, True, 61)), light(11, (True, True, None))])
    save([light(12, (True, True, None))])
    assert light_rows(worker_db) == [
        (0, 2, ON),
        (3, 4, OFF),
        (5, 6, UNREACHABLE),
        (7, 7, OFF),
        (8, 9, ON),
        (10, 10, (True, True, 61)),
        (11, 12, (True, True, None)),
    ]


def test_lights_with_the_same_name_in_two_rooms_are_two_lights(save, worker_db):
    save([light(0), light(0, OFF, room="attic"), light(0, name="Mirror")])
    save([light(1), light(1, OFF, room="attic"), light(1, OFF, name="Mirror"), reading(1)])
    assert light_rows(worker_db) == [(0, 1, ON), (0, 1, OFF)]
    assert light_rows(worker_db, "Mirror") == [(0, 0, ON), (1, 1, OFF)]
    assert worker_db.execute("SELECT count(*) FROM rooms").fetchone() == (2,)


def test_messages_that_come_twice_change_nothing(save, worker_db):
    messages = [light(0), light(1), light(2, OFF), light(3), light(4)]
    save(messages)
    rows = light_rows(worker_db)
    assert rows == [(0, 1, ON), (2, 2, OFF), (3, 4, ON)]
    for again in (messages, messages[2:], messages[:2], messages[1:2]):
        save(again)
        assert light_rows(worker_db) == rows


def test_nobody_knows_the_state_during_a_longer_pause(save, worker_db):
    save([light(0), light(10), light(20.1)])
    assert light_rows(worker_db) == [(0, 10, ON), (20.1, 20.1, ON)]


def test_a_wrong_clock_does_not_stop_the_right_states(store, save, worker_db):
    """For an hour, both kinds of rows exist. Then those from the future go away."""
    save([light(0), light(1)])
    save([light(500_000), light(500_001)])
    save([light(2), light(3, OFF), light(4, OFF)])
    right = [(0, 2, ON), (3, 4, OFF)]
    assert light_rows(worker_db) == [*right, (500_000, 500_001, ON)]
    trusted = START + timedelta(minutes=4)
    assert store.delete_wrong_lights(trusted) == 1
    assert light_rows(worker_db) == right
    assert store.delete_wrong_lights(trusted) == 0


@pytest.mark.parametrize("wrong", [ON, OFF])
def test_a_wrong_row_never_hides_what_a_light_really_reports(store, save, worker_db, wrong):
    """The clock was 20 minutes ahead for half an hour, and is right since minute 30."""
    save([light(minute, wrong) for minute in range(20, 51, 10)], minute=50)
    real = [light(30.5), light(31.5), light(32.5, UNREACHABLE)]
    for message in real:
        save([message], minute=(message.measured_at - START) / timedelta(minutes=1))
    rows = [(20, 50, wrong), (30.5, 31.5, ON), (32.5, 32.5, UNREACHABLE)]
    assert light_rows(worker_db) == rows
    save(real, minute=33)  # the broker sends them again
    assert light_rows(worker_db) == rows
    save([light(40, wrong)], minute=33)  # and also a wrong one, but its time has not come
    assert store.delete_wrong_lights(START + timedelta(minutes=33)) == 2
    assert light_rows(worker_db) == rows[1:]


def test_a_clock_that_was_behind_takes_no_states_away(save, worker_db):
    """It showed minute 10 after a restart, and then it was set to minute 60."""
    save([light(0), light(10), light(20), light(30)])
    save([light(10.5)], minute=10.5)
    save([light(11.5, OFF)], minute=11.5)
    save([light(60)], minute=60)
    assert light_rows(worker_db) == [
        (0, 30, ON), (10.5, 10.5, ON), (11.5, 11.5, OFF), (60, 60, ON),
    ]  # fmt: skip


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
def test_the_database_refuses_impossible_lights(save, worker_db, state):
    with pytest.raises(psycopg.errors.CheckViolation):
        save([reading(0), light(0, state)])
    assert count(worker_db) == 0


def test_old_states_of_lights_are_deleted_in_batches(store, save, worker_db):
    """But never one that is still confirmed, however long the light has been on."""
    save([light(minute, ON if minute % 2 else OFF) for minute in range(5)])
    save([light(minute, name="Mirror") for minute in range(10)])
    limit = START + timedelta(minutes=5)
    numbers = []
    while deleted := store.delete_older_than(limit, batch=2):
        numbers.append(deleted)
    assert numbers == [2, 2, 1]
    assert light_rows(worker_db) == []
    assert light_rows(worker_db, "Mirror") == [(0, 9, ON)]
