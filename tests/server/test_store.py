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
    later = START + timedelta(minutes=5)
    store.save([reading(0), reading(0, room="attic")])
    assert last_rejections(app) == {"bedroom": None, "attic": None}
    # Together with readings, in the wrong order, and twice.
    messages = [Rejection("bedroom", later), Rejection("bedroom", START), reading(1)]
    store.save(messages)
    store.save(messages)
    assert last_rejections(app) == {"bedroom": later, "attic": None}
    assert count(app) == 3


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
    limit = START + timedelta(minutes=5)
    numbers = []
    while deleted := store.delete_older_than(limit, batch=2):
        numbers.append(deleted)
    assert numbers == [4, 4, 2]  # two per room, and one per room at the end
    assert count(app) == 10
    assert app.execute("SELECT min(measured_at) FROM readings").fetchone() == (limit,)


def test_deleting_uses_the_primary_key(store, owner):
    """Without it, each batch would read the whole table."""
    from home_control_room.server import store as store_module

    store.save([reading(minute) for minute in range(3000)])
    owner.execute("ANALYZE")
    plan = owner.execute(
        "EXPLAIN " + store_module._DELETE_OLD, {"limit": START, "batch": 1000}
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
