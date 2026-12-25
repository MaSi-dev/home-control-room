"""The check of the humidity in the database: tickets, history, audit log, locks and time."""

import threading
import time
from datetime import timedelta

import psycopg
import pytest

from home_control_room.server import humidity_check, sessions, tickets
from home_control_room.server.humidity_check import check_room, check_rooms
from home_control_room.server.migrate import load_migrations, migrate


@pytest.fixture
def now(owner):
    """The time of the newest reading in these tests. The clock of the database is a bit later."""
    owner.execute("INSERT INTO rooms (name) VALUES ('bathroom'), ('bedroom')")
    return owner.execute("SELECT date_trunc('second', now()) - interval '1 second'").fetchone()[0]


@pytest.fixture
def add(owner, now):
    """Add one reading per minute. Each part is (minutes ago, until minutes ago, humidity)."""

    def add(*parts, room=1):
        for first, last, humidity in parts:
            owner.execute(
                "INSERT INTO readings SELECT %s, %s - n * interval '1 minute', 20, %s, 87, -66 "
                "FROM generate_series(%s, %s, -1) AS n",
                [room, now, humidity, first, last],
            )

    return add


def found(owner, now, room=1):
    """Return (opened, closed, highest) of each ticket, in minutes before now."""

    def minutes(time):
        return None if time is None else (now - time) / timedelta(minutes=1)

    rows = owner.execute(
        "SELECT opened_at, closed_at, highest_humidity::float8 FROM tickets WHERE room_id = %s "
        "ORDER BY id",
        [room],
    )
    return [(minutes(opened), minutes(closed), highest) for opened, closed, highest in rows]


def log_in(connection, user):
    """Return a login, as the API has it."""
    with connection.transaction():
        return sessions.Login(user, sessions.create(connection, user.id))


def test_a_ticket_opens_and_closes(app, owner, now, add):
    add((70, 41, 70), (40, 40, 71.5))
    assert check_rooms(app) is False
    assert found(owner, now) == [(40, None, 71.5)]
    row = owner.execute(
        "SELECT number, room_id, status, priority, assignee_id, version, open_above, close_below, "
        "minutes FROM tickets"
    ).fetchone()
    assert row == ("INC-000001", 1, "new", "medium", None, 1, 65, 60, 30)
    add((39, 1, 55), (0, 0, 55))
    check_rooms(app)
    assert found(owner, now) == [(40, 9, 71.5)]
    assert owner.execute("SELECT status, version FROM tickets").fetchone() == ("closed", 2)

    history = owner.execute(
        "SELECT time, actor_id, kind, changes, text FROM ticket_history ORDER BY id"
    ).fetchall()
    assert history == [
        (now - timedelta(minutes=40), None, "opened", {}, None),
        (now - timedelta(minutes=9), None, "closed", {"status": ["new", "closed"]}, None),
    ]
    details = {"number": "INC-000001", "room": "bathroom"}
    log = owner.execute("SELECT actor_id, action, target, details FROM audit_log ORDER BY id")
    assert log.fetchall() == [
        (None, "ticket.opened", "ticket:1", details),
        (None, "ticket.closed", "ticket:1", details | {"changes": {"status": ["new", "closed"]}}),
    ]
    # Checking again changes nothing.
    check_rooms(app)
    assert owner.execute("SELECT count(*) FROM audit_log").fetchone() == (2,)


def test_a_backlog_gives_the_same_tickets_as_readings_in_time(app, owner, now, add):
    parts = [(200, 160, 70), (159, 150, 80.5), (149, 100, 50), (99, 60, 66)]
    add(*parts)
    check_rooms(app)
    for first, last, humidity in parts:
        for minute in range(first, last - 1, -7):
            add((minute, max(minute - 6, last), humidity), room=2)
            check_rooms(app)
    assert found(owner, now) == [(170, 119, 80.5), (69, None, 66)]
    assert found(owner, now, room=2) == found(owner, now)


@pytest.mark.parametrize("batch", [1, 3, 20, 100])
def test_a_long_backlog_is_checked_in_parts(app, owner, now, add, batch):
    add((200, 160, 70), (159, 100, 50), (99, 60, 66))
    count = 1
    while check_room(app, 1, batch=batch):
        count += 1
    assert count == 141 // batch + 1
    assert found(owner, now) == [(170, 129, 70), (69, None, 66)]


def test_the_highest_humidity_of_an_open_ticket_grows_without_a_new_version(app, owner, now, add):
    add((60, 20, 70))
    check_rooms(app)
    add((19, 19, 77), (18, 10, 62))
    check_rooms(app)
    assert found(owner, now) == [(30, None, 77)]
    assert owner.execute("SELECT version FROM tickets").fetchone() == (1,)
    assert owner.execute("SELECT count(*) FROM ticket_history").fetchone() == (1,)


def test_limits_belong_to_the_room_and_the_ticket_keeps_those_from_its_opening(
    app, owner, now, add
):
    for room in (1, 2):
        add((60, 0, 62), room=room)
    owner.execute(
        "UPDATE rooms SET humidity_open_above = 61.5, humidity_close_below = 50, "
        "humidity_minutes = 45 WHERE id = 1"
    )
    check_rooms(app)
    assert found(owner, now) == [(15, None, 62)]
    assert found(owner, now, room=2) == []
    owner.execute("UPDATE rooms SET humidity_open_above = 95, humidity_close_below = 90")
    owner.execute("INSERT INTO readings VALUES (1, now(), 20, 62, 87, -66)")
    check_rooms(app)
    (status, *limits) = owner.execute(
        "SELECT status, open_above, close_below, minutes FROM tickets"
    ).fetchone()
    assert (status, limits) == ("closed", [61.5, 50, 45])


def test_late_readings_complete_a_series_but_are_not_checked_themselves(app, owner, now, add):
    add((60, 45, 70), (30, 20, 70))
    check_rooms(app)
    assert found(owner, now) == []  # because of the gap
    add((44, 31, 70))
    check_rooms(app)
    assert found(owner, now) == []  # no new reading
    add((19, 19, 70))
    check_rooms(app)
    assert found(owner, now) == [(19, None, 70)]


def test_readings_in_the_future_wait_for_their_time(app, owner, now, add):
    add((25, -4, 70))  # with the last ones, it would be 30 minutes
    check_rooms(app)
    assert found(owner, now) == []
    checked_until = owner.execute("SELECT humidity_checked_until FROM rooms WHERE id = 1")
    assert checked_until.fetchone() == (now,)


def test_nothing_waits_for_a_time_that_was_wrong(app, owner, now, add):
    """The clock was in the future, and is right again."""
    owner.execute("UPDATE rooms SET humidity_checked_until = now() + interval '1 year'")
    add((60, 1, 70))
    check_rooms(app)
    assert found(owner, now) == []
    owner.execute("INSERT INTO readings VALUES (1, clock_timestamp(), 20, 70, 87, -66)")
    check_rooms(app)
    ((opened, closed, highest),) = found(owner, now)
    assert (round(opened), closed, highest) == (0, None, 70)


def test_a_room_without_readings_and_deleted_readings(app, owner, now, add):
    check_rooms(app)
    add((100, 60, 70))
    check_rooms(app)
    owner.execute("DELETE FROM readings")
    check_rooms(app)
    assert found(owner, now) == [(70, None, 70)]
    assert found(owner, now, room=2) == []
    add((31, 0, 50))
    check_rooms(app)
    assert found(owner, now) == [(70, 1, 70)]


def test_old_readings_create_no_tickets_when_this_part_is_installed(
    migrated_database, database_url
):
    """The first fixture creates the role of the programs, which belongs to the whole server."""
    steps = load_migrations()
    number = next(i for i, step in enumerate(steps) if "CREATE TABLE tickets" in step.script)
    with psycopg.connect(database_url, autocommit=True) as connection:
        migrate(connection, steps[:number])
        connection.execute("SET search_path = hcr")
        connection.execute("INSERT INTO rooms (name) VALUES ('bathroom')")
        connection.execute(
            "INSERT INTO readings SELECT 1, now() - n * interval '1 minute', 20, 70, 87, -66 "
            "FROM generate_series(1, 100) AS n"
        )
        migrate(connection, steps)
        check_rooms(connection)
        assert connection.execute("SELECT count(*) FROM tickets").fetchone() == (0,)
        # But they are the beginning of a series that is still running.
        connection.execute("INSERT INTO readings VALUES (1, clock_timestamp(), 20, 70, 87, -66)")
        check_rooms(connection)
        assert connection.execute("SELECT count(*) FROM tickets").fetchone() == (1,)


# --- Closed by a person ---


def close_by_person(owner, now, minutes_ago, actor=1):
    owner.execute(
        "UPDATE tickets SET status = 'closed', closed_at = %s",
        [now - timedelta(minutes=minutes_ago)],
    )
    owner.execute(
        "INSERT INTO ticket_history (ticket_id, actor_id, kind) VALUES (1, %s, 'closed')", [actor]
    )


def test_after_a_person_closed_a_ticket_the_series_starts_again(app, owner, now, add, add_user):
    add_user("alex", "admin")
    add((100, 40, 70))
    check_rooms(app)
    close_by_person(owner, now, 39.5)
    add((39, 10, 70))
    check_rooms(app)
    assert found(owner, now)[1:] == []
    add((9, 9, 70))
    check_rooms(app)
    assert found(owner, now)[1:] == [(9, None, 70)]


def test_after_the_system_closed_a_ticket_older_readings_count(app, owner, now, add):
    add((100, 40, 70))
    check_rooms(app)
    close_by_person(owner, now, 39.5, actor=None)
    add((39, 39, 70))
    check_rooms(app)
    assert found(owner, now)[1:] == [(39, None, 70)]


def test_the_same_result_if_the_worker_did_not_run_when_the_person_closed(
    app, owner, now, add, add_user
):
    add_user("alex", "admin")
    add((100, 60, 70))
    check_rooms(app)
    add((59, 0, 70))
    close_by_person(owner, now, 39.5)
    check_rooms(app)
    assert found(owner, now)[1:] == [(9, None, 70)]


# --- At the same time ---


def in_background(work):
    errors = []

    def run():
        try:
            work()
        except Exception as error:
            errors.append(error)

    thread = threading.Thread(target=run)
    thread.start()
    return thread, errors


def wait_for_a_lock(owner):
    for _ in range(500):
        if owner.execute(
            "SELECT FROM pg_stat_activity WHERE datname = current_database() "
            "AND wait_event_type = 'Lock'"
        ).fetchall():
            return
        time.sleep(0.01)
    pytest.fail("nothing waits")


@pytest.fixture
def second(app):
    """Another connection of the programs."""
    parameters = app.info.get_parameters() | {"password": app.info.password}
    with psycopg.connect(**parameters, autocommit=True) as connection:
        yield connection


def test_two_workers_at_the_same_time_open_one_ticket(app, second, owner, now, add):
    add((60, 0, 70))
    with app.transaction():
        check_room(app, 1)
        thread, errors = in_background(lambda: check_room(second, 1))
        wait_for_a_lock(owner)
    thread.join()
    assert errors == []
    assert found(owner, now) == [(30, None, 70)]
    assert owner.execute("SELECT count(*) FROM ticket_history").fetchone() == (1,)


def test_the_database_refuses_a_second_open_ticket(app, owner, now, add):
    add((60, 0, 70))
    check_rooms(app)
    with pytest.raises(psycopg.errors.UniqueViolation):
        app.execute(
            "INSERT INTO tickets (room_id, status, opened_at, open_above, close_below, minutes, "
            "highest_humidity) VALUES (1, 'on_hold', now(), 65, 60, 30, 70)"
        )


def test_the_check_does_not_stop_the_storing_of_readings(app, second, now, add):
    add((60, 0, 70))
    with app.transaction():
        check_room(app, 1)
        second.execute("SET lock_timeout = '200ms'")
        second.execute(
            "INSERT INTO readings VALUES (1, now() + interval '1 minute', 20, 50, 87, -66)"
        )


def test_the_system_waits_for_a_person_and_then_leaves_the_closed_ticket_alone(
    app, second, owner, now, add, add_user
):
    by = log_in(app, add_user("alex", "admin"))
    add((100, 60, 70))
    check_rooms(app)
    add((59, 0, 50))
    with app.transaction():
        tickets.change(app, by, 1, {"version": 1, "status": "closed"})
        thread, errors = in_background(lambda: check_room(second, 1))
        wait_for_a_lock(owner)
    thread.join()
    assert errors == []
    assert owner.execute("SELECT version FROM tickets").fetchall() == [(2,)]
    kinds = owner.execute("SELECT kind, actor_id FROM ticket_history ORDER BY id").fetchall()
    assert kinds == [("opened", None), ("closed", by.user.id)]


def test_a_person_waits_for_the_system_and_gets_a_conflict(app, second, owner, now, add, add_user):
    by = log_in(app, add_user("alex", "admin"))
    add((100, 60, 70))
    check_rooms(app)
    add((59, 0, 50))
    with app.transaction():
        check_room(app, 1)
        change = {"version": 1, "priority": "high"}
        thread, errors = in_background(lambda: tickets.change(second, by, 1, change))
        wait_for_a_lock(owner)
    thread.join()
    assert [error.code for error in errors] == ["conflict"]
    assert owner.execute("SELECT status, priority FROM tickets").fetchall() == [
        ("closed", "medium")
    ]


def test_a_locked_room_is_skipped_until_the_next_check(app, owner, now, add, caplog):
    for room in (1, 2):
        add((60, 0, 70), room=room)
    with owner.transaction():
        owner.execute("SELECT FROM rooms WHERE id = 1 FOR UPDATE")
        start = time.monotonic()
        check_rooms(app)
        assert time.monotonic() - start < 3
    assert caplog.messages == ["cannot check the humidity of room 1: LockNotAvailable"]
    assert (found(owner, now), len(found(owner, now, room=2))) == ([], 1)
    check_rooms(app)
    assert len(found(owner, now)) == 1


# --- All or nothing ---


@pytest.mark.parametrize("table", ["audit_log", "ticket_history", "tickets"])
def test_the_system_changes_nothing_without_an_entry(app, owner, now, add, caplog, table):
    add((60, 0, 70))
    owner.execute(f"REVOKE INSERT ON {table} FROM hcr_app")
    check_rooms(app)
    assert caplog.messages == ["cannot check the humidity of room 1: InsufficientPrivilege"]
    for name in ("tickets", "ticket_history", "audit_log"):
        assert owner.execute(f"SELECT count(*) FROM {name}").fetchone() == (0,)  # noqa: S608
    owner.execute(f"GRANT INSERT ON {table} TO hcr_app")
    check_rooms(app)  # nothing was lost
    assert found(owner, now) == [(30, None, 70)]


def test_a_lost_connection_is_an_outage(app, owner, now, monkeypatch, caplog):
    def check_room(connection, room_id):
        owner.execute("SELECT pg_terminate_backend(%s)", [connection.info.backend_pid])
        connection.execute("SELECT 1")

    monkeypatch.setattr(humidity_check, "check_room", check_room)
    with pytest.raises(psycopg.OperationalError):
        check_rooms(app)
    assert caplog.messages == []


# --- Cheap enough for a Raspberry Pi ---


def test_the_check_reads_only_the_newest_readings(app, owner, now):
    owner.execute(
        "INSERT INTO readings SELECT room, now() - n * interval '1 minute', 20, 62, 87, -66 "
        "FROM generate_series(1, 30000) AS n, generate_series(1, 2) AS room"
    )
    owner.execute("UPDATE rooms SET humidity_checked_until = now() - interval '90 seconds'")
    owner.execute("ANALYZE readings")
    for query, times in (
        (humidity_check._NEW_READINGS, ["now() - interval '90 seconds'", "now()"]),
        (humidity_check._READINGS_BEFORE, ["now() - interval '45 minutes'", "now()"]),
    ):
        plan = "\n".join(
            row[0]
            for row in owner.execute(
                "EXPLAIN (ANALYZE, COSTS OFF, TIMING OFF) "
                + query.replace("%s", "{}").format(1, *times, 10_000)
            )
        )
        assert "readings_pkey" in plan
        assert "Seq Scan" not in plan
        assert "Sort" not in plan


def test_the_position_is_not_stored_every_minute(app, owner, now, add):
    def position():
        (time,) = owner.execute("SELECT humidity_checked_until FROM rooms WHERE id = 1").fetchone()
        return (now - time) / timedelta(minutes=1)

    add((60, 20, 62))
    check_rooms(app)
    assert position() == 20
    add((19, 16, 62))
    check_rooms(app)
    assert position() == 20
    add((15, 15, 62))
    check_rooms(app)
    assert position() == 15


# --- Values in the database ---


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE rooms SET humidity_open_above = 95.1",
        "UPDATE rooms SET humidity_close_below = 29.9",
        "UPDATE rooms SET humidity_close_below = 65",
        "UPDATE rooms SET humidity_minutes = 4",
        "UPDATE rooms SET humidity_minutes = 241",
        "UPDATE tickets SET status = 'open'",
        "UPDATE tickets SET priority = 'urgent'",
        "UPDATE tickets SET status = 'closed'",
        "UPDATE tickets SET closed_at = now()",
        "UPDATE tickets SET highest_humidity = 101",
        "INSERT INTO ticket_history (ticket_id, kind) VALUES (1, 'comment')",
        "INSERT INTO ticket_history (ticket_id, kind) VALUES (1, 'deleted')",
        "INSERT INTO ticket_history (ticket_id, kind, text) VALUES (1, 'changed', 'x')",
        "INSERT INTO ticket_history (ticket_id, kind, text) VALUES (1, 'comment', '')",
    ],
)
def test_the_database_refuses_wrong_values(app, now, add, change):
    add((60, 0, 70))
    check_rooms(app)
    with pytest.raises(psycopg.errors.CheckViolation):
        app.execute(change)


def test_ticket_numbers(owner, now):
    for ticket_id in (1, 999_999, 1_000_000):
        owner.execute(
            "INSERT INTO tickets (id, room_id, status, opened_at, closed_at, open_above, "
            "close_below, minutes, highest_humidity) OVERRIDING SYSTEM VALUE "
            "VALUES (%s, 1, 'closed', now(), now(), 65, 60, 30, 70)",
            [ticket_id],
        )
    numbers = [row[0] for row in owner.execute("SELECT number FROM tickets ORDER BY id")]
    assert numbers == ["INC-000001", "INC-999999", "INC-1000000"]
