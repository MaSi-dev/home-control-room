from datetime import UTC, datetime, timedelta
from decimal import Decimal

import psycopg
import pytest

from home_control_room.server.readings import Reading, Rejection
from home_control_room.server.store import ReadingStore

START = datetime(2030, 1, 1, tzinfo=UTC)


def reading(minute, room="bedroom", temperature=20.5):
    return Reading(room, START + timedelta(minutes=minute), temperature, 49.9, 87, -61)


def count(connection):
    return connection.execute("SELECT count(*) FROM readings").fetchone()[0]


@pytest.fixture
def store(app):
    return ReadingStore(app)


def test_first_reading_creates_the_room(store, app):
    store.save([reading(0), reading(0, room="Küche", temperature=-5.3), reading(1)])
    store.save([reading(2)])
    assert app.execute("SELECT name FROM rooms ORDER BY id").fetchall() == [
        ("bedroom",),
        ("Küche",),
    ]
    rows = app.execute(
        "SELECT name, measured_at, temperature, humidity, battery, rssi "
        "FROM readings JOIN rooms ON rooms.id = room_id ORDER BY measured_at, name"
    ).fetchall()
    assert len(rows) == 4
    assert rows[0] == ("Küche", START, Decimal("-5.3"), Decimal("49.9"), 87, -61)


def test_same_reading_is_stored_once_and_the_first_one_wins(store, app):
    store.save([reading(0), reading(0)])
    store.save([reading(0, temperature=99.0), reading(1)])
    assert app.execute("SELECT temperature FROM readings ORDER BY measured_at").fetchall() == [
        (Decimal("20.5"),),
        (Decimal("20.5"),),
    ]


def last_rejections(connection):
    return dict(connection.execute("SELECT name, last_rejected_at FROM rooms").fetchall())


def test_rejection_is_noted_for_its_room(store, app):
    earlier = datetime.now(UTC) - timedelta(days=1)
    later = earlier + timedelta(minutes=5)
    store.save([reading(0), reading(0, room="attic")])
    assert last_rejections(app) == {"bedroom": None, "attic": None}
    # Together with readings, in the wrong order, and twice.
    messages = [Rejection("bedroom", later), Rejection("bedroom", earlier), reading(1)]
    store.save(messages)
    store.save(messages)
    assert last_rejections(app) == {"bedroom": later, "attic": None}
    assert count(app) == 3


def test_a_rejection_from_a_wrong_clock_does_not_stay(store, app):
    now = datetime.now(UTC)
    store.save([Rejection("bedroom", now + timedelta(days=365))])
    store.save([Rejection("bedroom", now)])
    assert last_rejections(app) == {"bedroom": now}


def test_rejection_creates_a_room_without_readings(store, app):
    store.save([Rejection("attic", START)])
    assert last_rejections(app) == {"attic": START}
    assert count(app) == 0


def test_all_or_nothing(store, app):
    with pytest.raises(psycopg.errors.CheckViolation):
        store.save([reading(0), Reading("bedroom", START, 20.5, 101.0, 87, -61)])
    assert count(app) == 0
    assert app.execute("SELECT count(*) FROM rooms").fetchone() == (0,)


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


def test_old_readings_are_deleted_in_batches(store, app):
    store.save([reading(minute, room) for minute in range(10) for room in ("bedroom", "attic")])
    app.execute("UPDATE rooms SET humidity_checked_until = %s", [START + timedelta(minutes=9)])
    limit = START + timedelta(minutes=5)
    numbers = []
    while deleted := store.delete_older_than(limit, batch=2):
        numbers.append(deleted)
    assert numbers == [4, 4, 2]  # two per room, and one per room at the end
    assert count(app) == 10
    assert app.execute("SELECT min(measured_at) FROM readings").fetchone() == (limit,)


def test_readings_that_were_not_checked_are_not_deleted(store, app):
    limit = START + timedelta(days=1)
    minutes = [0, 1, 24 * 60 + 200]
    for room, checked in (("done", 24 * 60 + 200), ("behind", 1), ("silent", 2000)):
        store.save([reading(minute, room) for minute in minutes])
        app.execute(
            "UPDATE rooms SET humidity_checked_until = %s WHERE name = %s",
            [START + timedelta(minutes=checked), room],
        )
    assert store.delete_older_than(limit) == 4
    assert store.delete_older_than(limit) == 0
    rooms = "SELECT name, count(*) FROM readings JOIN rooms ON rooms.id = room_id GROUP BY name"
    # The last reading of `behind` can belong to a series that began before the limit.
    assert dict(app.execute(rooms).fetchall()) == {"done": 1, "behind": 3, "silent": 1}
    assert store.rooms_behind(limit) == 1
    app.execute("UPDATE rooms SET humidity_checked_until = %s", [limit + timedelta(days=1)])
    assert store.rooms_behind(limit) == 0
    assert store.delete_older_than(limit) == 2


def test_deleting_uses_the_primary_key(store, owner):
    """Without it, each batch would read the whole table."""
    from home_control_room.server import store as store_module

    store.save([reading(minute) for minute in range(3000)])
    owner.execute("ANALYZE")
    plan = owner.execute(
        "EXPLAIN " + store_module._DELETE_OLD,
        {"limit": START, "series": timedelta(hours=4), "batch": 1000},
    ).fetchall()
    text = "\n".join(line for (line,) in plan)
    assert "readings_pkey" in text
    assert "Seq Scan on readings" not in text


@pytest.mark.parametrize(
    "statement",
    [
        "CREATE TABLE extra (id integer)",
        "CREATE TABLE public.extra (id integer)",
        "CREATE SCHEMA extra",
        "ALTER TABLE readings ADD COLUMN extra integer",
        "DROP TABLE readings",
        "TRUNCATE readings",
        "UPDATE readings SET temperature = 0",
        "DELETE FROM rooms",
        "UPDATE rooms SET name = 'other'",
        "UPDATE rooms SET created_at = now()",
        "SELECT * FROM schema_migrations",
        "DELETE FROM schema_migrations",
        "CREATE ROLE extra",
        "ALTER ROLE hcr_app SUPERUSER",
    ],
)
def test_programs_may_not_do_more_than_they_need(store, app, statement):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        app.execute(statement)
