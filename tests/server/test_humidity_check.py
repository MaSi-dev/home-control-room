"""The check of the humidity in the database: tickets, history, audit log, locks and time."""

import threading
import time
from datetime import timedelta

import psycopg
import pytest

from home_control_room.server import humidity_check, sessions, tickets
from home_control_room.server.humidity_check import check_all, check_room, forget_wrong_times
from home_control_room.server.migrate import load_migrations, migrate
from home_control_room.server.readings import Reading, Rejection, WrongTimes


@pytest.fixture
def now(owner):
    """The time of the newest reading in these tests. The clock of the database is a bit later."""
    owner.execute(
        "INSERT INTO rooms (name, humidity_checked_until) "
        "SELECT name, now() - interval '1 day' FROM unnest(ARRAY['bathroom', 'bedroom']) AS name"
    )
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


def test_a_ticket_opens_and_closes(worker_db, owner, now, add):
    add((70, 41, 70), (40, 40, 71.5))
    check_all(worker_db)
    assert found(owner, now) == [(40, None, 71.5)]
    row = owner.execute(
        "SELECT number, room_id, status, priority, assignee_id, version, open_above, close_below, "
        "minutes FROM tickets"
    ).fetchone()
    assert row == ("INC-000001", 1, "new", "medium", None, 1, 65, 60, 30)
    add((39, 1, 55), (0, 0, 55))
    check_all(worker_db)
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
    check_all(worker_db)
    assert owner.execute("SELECT count(*) FROM audit_log").fetchone() == (2,)


def test_a_backlog_gives_the_same_tickets_as_readings_in_time(worker_db, owner, now, add):
    parts = [(200, 160, 70), (159, 150, 80.5), (149, 100, 50), (99, 60, 66)]
    add(*parts)
    check_all(worker_db)
    for first, last, humidity in parts:
        for minute in range(first, last - 1, -7):
            add((minute, max(minute - 6, last), humidity), room=2)
            check_all(worker_db)
    assert found(owner, now) == [(170, 119, 80.5), (69, None, 66)]
    assert found(owner, now, room=2) == found(owner, now)


@pytest.mark.parametrize("batch", [1, 3, 20, 100])
def test_a_long_backlog_is_checked_in_parts(worker_db, owner, now, add, batch):
    add((200, 160, 70), (159, 100, 50), (99, 60, 66))
    count = 1
    while check_room(worker_db, 1, batch=batch):
        count += 1
    assert count == 141 // batch + 1
    assert found(owner, now) == [(170, 129, 70), (69, None, 66)]


def test_the_highest_humidity_of_an_open_ticket_grows_without_a_new_version(
    worker_db, owner, now, add
):
    add((60, 20, 70))
    check_all(worker_db)
    add((19, 19, 77), (18, 10, 62))
    check_all(worker_db)
    assert found(owner, now) == [(30, None, 77)]
    assert owner.execute("SELECT version FROM tickets").fetchone() == (1,)
    assert owner.execute("SELECT count(*) FROM ticket_history").fetchone() == (1,)


def test_limits_belong_to_the_room_and_the_ticket_keeps_those_from_its_opening(
    worker_db, owner, now, add
):
    for room in (1, 2):
        add((60, 0, 62), room=room)
    owner.execute(
        "UPDATE rooms SET humidity_open_above = 61.5, humidity_close_below = 50, "
        "humidity_minutes = 45 WHERE id = 1"
    )
    check_all(worker_db)
    assert found(owner, now) == [(15, None, 62)]
    assert found(owner, now, room=2) == []
    owner.execute("UPDATE rooms SET humidity_open_above = 95, humidity_close_below = 90")
    owner.execute("INSERT INTO readings VALUES (1, now(), 20, 62, 87, -66)")
    check_all(worker_db)
    (status, *limits) = owner.execute(
        "SELECT status, open_above, close_below, minutes FROM tickets"
    ).fetchone()
    assert (status, limits) == ("closed", [61.5, 50, 45])


def test_late_readings_complete_a_series_but_are_not_checked_themselves(worker_db, owner, now, add):
    add((60, 45, 70), (30, 20, 70))
    check_all(worker_db)
    assert found(owner, now) == []  # because of the gap
    add((44, 31, 70))
    check_all(worker_db)
    assert found(owner, now) == []  # no new reading
    add((19, 19, 70))
    check_all(worker_db)
    assert found(owner, now) == [(19, None, 70)]


def test_readings_in_the_future_wait_for_their_time(worker_db, owner, now, add):
    add((25, -4, 70))  # with the last ones, it would be 30 minutes
    check_all(worker_db)
    assert found(owner, now) == []
    checked_until = owner.execute("SELECT humidity_checked_until FROM rooms WHERE id = 1")
    assert checked_until.fetchone() == (now,)


def test_a_room_without_readings_and_deleted_readings(worker_db, owner, now, add):
    check_all(worker_db)
    add((100, 60, 70))
    check_all(worker_db)
    owner.execute("DELETE FROM readings")
    check_all(worker_db)
    assert found(owner, now) == [(70, None, 70)]
    assert found(owner, now, room=2) == []
    add((31, 0, 50))
    check_all(worker_db)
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
        check_all(connection)
        assert connection.execute("SELECT count(*) FROM tickets").fetchone() == (0,)
        # The same is true for a room that becomes known later, also much later.
        connection.execute("INSERT INTO rooms (name) VALUES ('attic')")
        connection.execute(
            "INSERT INTO readings SELECT 2, measured_at, temperature, humidity, battery, rssi "
            "FROM readings WHERE room_id = 1"
        )
        positions = "SELECT count(DISTINCT humidity_checked_until) FROM rooms"
        assert connection.execute(positions).fetchone() == (1,)
        check_all(connection)
        assert connection.execute("SELECT count(*) FROM tickets").fetchone() == (0,)
        # But they are the beginning of a series that is still running.
        connection.execute("INSERT INTO readings VALUES (1, clock_timestamp(), 20, 70, 87, -66)")
        check_all(connection)
        assert connection.execute("SELECT count(*) FROM tickets").fetchone() == (1,)


# --- Closed by a person ---


def close_by_person(owner, now, minutes_ago, actor=1):
    owner.execute(
        "UPDATE tickets SET status = 'closed', closed_at = %s",
        [now - timedelta(minutes=minutes_ago)],
    )
    owner.execute(
        "INSERT INTO ticket_history (ticket_id, time, actor_id, kind) "
        "SELECT id, closed_at, %s, 'closed' FROM tickets",
        [actor],
    )


def test_after_a_person_closed_a_ticket_the_series_starts_again(
    worker_db, owner, now, add, add_user
):
    add_user("alex", "admin")
    add((100, 40, 70))
    check_all(worker_db)
    close_by_person(owner, now, 39.5)
    add((39, 10, 70))
    check_all(worker_db)
    assert found(owner, now)[1:] == []
    add((9, 9, 70))
    check_all(worker_db)
    assert found(owner, now)[1:] == [(9, None, 70)]


def test_after_the_system_closed_a_ticket_older_readings_count(worker_db, owner, now, add):
    add((100, 40, 70))
    check_all(worker_db)
    close_by_person(owner, now, 39.5, actor=None)
    add((39, 39, 70))
    check_all(worker_db)
    assert found(owner, now)[1:] == [(39, None, 70)]


def test_the_same_result_if_the_worker_did_not_run_when_the_person_closed(
    worker_db, owner, now, add, add_user
):
    add_user("alex", "admin")
    add((100, 60, 70))
    check_all(worker_db)
    add((59, 0, 70))
    close_by_person(owner, now, 39.5)
    check_all(worker_db)
    assert found(owner, now)[1:] == [(9, None, 70)]


# --- Each reading is checked once ---


def test_lower_limits_open_a_ticket_only_with_a_new_reading(worker_db, owner, now, add):
    add((60, 10, 62))
    check_all(worker_db)
    add((9, 7, 62))
    check_all(worker_db)
    owner.execute("UPDATE rooms SET humidity_open_above = 61")
    check_all(worker_db)
    assert found(owner, now) == []
    add((6, 6, 62))
    check_all(worker_db)
    assert found(owner, now) == [(6, None, 62)]


def test_higher_limits_close_a_ticket_only_with_a_new_reading(worker_db, owner, now, add):
    add((100, 60, 70), (59, 20, 62))
    check_all(worker_db)
    add((19, 17, 62))
    check_all(worker_db)
    owner.execute("UPDATE rooms SET humidity_close_below = 63")
    check_all(worker_db)
    assert found(owner, now) == [(70, None, 70)]
    add((16, 16, 62))
    check_all(worker_db)
    assert found(owner, now) == [(70, 16, 70)]


def test_a_gap_that_is_filled_late_opens_a_ticket_only_with_a_new_reading(
    worker_db, owner, now, add
):
    add((60, 45, 70), (30, 20, 70))
    check_all(worker_db)
    add((19, 17, 70))
    check_all(worker_db)
    add((44, 31, 70))
    check_all(worker_db)
    assert found(owner, now) == []
    add((16, 16, 70))
    check_all(worker_db)
    assert found(owner, now) == [(16, None, 70)]


# --- A wrong clock ---


@pytest.fixture
def set_clock(monkeypatch, now):
    """Set the clock that the check uses, in minutes from now."""

    def set_clock(minutes):
        time = (now + timedelta(minutes=minutes)).isoformat()
        monkeypatch.setattr(humidity_check, "_NOW", f"SELECT '{time}'::timestamptz")

    return set_clock


def check_steady(connection):
    """As in the worker, one hour after somebody has set the clock."""
    (now,) = connection.execute(humidity_check._NOW).fetchone()
    forget_wrong_times(connection, WrongTimes(now))
    check_all(connection)


YEAR = 365 * 24 * 60


@pytest.mark.parametrize("ahead", [120, YEAR])
def test_after_a_wrong_time_no_reading_is_checked_again(
    worker_db, owner, now, add, set_clock, ahead
):
    set_clock(ahead)
    add((90 - ahead, 50 - ahead, 70), (49 - ahead, -ahead, 50))
    check_all(worker_db)
    wrong = found(owner, now)
    assert wrong == [(60 - ahead, 19 - ahead, 70)]
    set_clock(0)
    check_all(worker_db)
    add((0, 0, 50))
    check_steady(worker_db)
    # When the wrong time really comes, the readings of that time are still there.
    set_clock(ahead + 1)
    check_steady(worker_db)
    add((-ahead - 1, -ahead - 1, 50))
    check_steady(worker_db)
    assert found(owner, now) == wrong


def test_a_wrong_time_does_not_stop_the_tickets_for_long(worker_db, owner, now, add, set_clock):
    set_clock(YEAR)
    add((-YEAR + 5, -YEAR, 50))
    check_all(worker_db)
    set_clock(0)
    add((60, 0, 70))
    check_all(worker_db)
    assert found(owner, now) == []  # it waits, because the clock can still be corrected
    marked = owner.execute("SELECT count(*) FROM readings WHERE clock_was_wrong")
    assert marked.fetchone() == (0,)
    check_steady(worker_db)
    assert found(owner, now) == []  # none of these is new
    set_clock(1)
    add((-1, -1, 70))
    check_all(worker_db)
    assert found(owner, now) == [(-1, None, 70)]


def test_readings_from_the_future_never_count_after_the_clock_was_steady(
    worker_db, owner, now, add, set_clock
):
    """The worker stored them while the clock was wrong, but the check never saw that time."""
    add((-YEAR, -YEAR - 60, 70), (3, 0, 50), (-4, -4, 50))
    marked = "SELECT count(*), min(measured_at) FROM readings WHERE clock_was_wrong"
    check_all(worker_db)
    assert owner.execute(marked).fetchone() == (0, None)  # the clock can still be corrected
    check_steady(worker_db)
    # The reading in 4 minutes is normal, because clocks differ a little.
    assert owner.execute(marked).fetchone() == (61, now + timedelta(minutes=YEAR))
    set_clock(YEAR + 70)
    check_all(worker_db)
    assert found(owner, now) == []


def test_all_wrong_times_are_forgotten_or_none(worker_db, owner, now, add, set_clock, monkeypatch):
    """If only some readings were marked, the rest could become the past while nothing runs."""
    monkeypatch.setattr(humidity_check, "BATCH", 50)
    for room in (1, 2):
        add((-60, -160, 70), (0, 0, 50), room=room)
    owner.execute("UPDATE rooms SET last_rejected_at = %s", [now + timedelta(hours=1)])
    state = (
        "SELECT (SELECT count(*) FROM readings WHERE clock_was_wrong), "
        "(SELECT count(*) FROM rooms WHERE last_rejected_at IS NULL)"
    )
    owner.execute("REVOKE UPDATE (last_rejected_at) ON rooms FROM hcr_worker")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        forget_wrong_times(worker_db, WrongTimes(now))
    assert owner.execute(state).fetchone() == (0, 0)
    owner.execute("GRANT UPDATE (last_rejected_at) ON rooms TO hcr_worker")
    assert forget_wrong_times(worker_db, WrongTimes(now)) == 202
    assert owner.execute(state).fetchone() == (202, 2)
    # Then the worker is off until that time has come.
    set_clock(200)
    check_all(worker_db)
    assert found(owner, now) == found(owner, now, room=2) == []


def test_forgetting_keeps_what_is_right(worker_db, owner, now, add):
    add((60, -5, 70))
    rejected = now + timedelta(minutes=5)
    owner.execute("UPDATE rooms SET last_rejected_at = %s", [rejected])
    checked = "SELECT humidity_checked_until, last_rejected_at FROM rooms WHERE id = 1"
    before = owner.execute(checked).fetchone()
    assert forget_wrong_times(worker_db, WrongTimes(now)) == 0
    assert owner.execute(checked).fetchone() == before


def test_forgetting_keeps_what_was_stored_since_the_clock_can_be_trusted(
    worker_db, owner, now, add
):
    """It can work much later than in that moment. The second room has seen the wrong time."""
    add((-6, -9, 70))
    add((-1, -9, 70), room=2)
    ahead = now + timedelta(minutes=5)
    owner.execute("UPDATE rooms SET last_rejected_at = %s", [now + timedelta(minutes=8)])
    owner.execute("UPDATE rooms SET humidity_checked_until = %s WHERE id = 2", [ahead])
    wrong_times = WrongTimes(now)
    for room, minute, humidity in (("bathroom", 7, 70), ("bedroom", 2, 70), ("bedroom", 3, 50)):
        time_ = now + timedelta(minutes=minute)
        wrong_times.remember(Reading(room, time_, 20.0, humidity, 87, -66))
    wrong_times.remember(Rejection("bedroom", now + timedelta(minutes=8)))
    assert forget_wrong_times(worker_db, wrong_times) == 3 + 8
    kept = owner.execute(
        "SELECT room_id, measured_at FROM readings WHERE NOT clock_was_wrong ORDER BY room_id"
    ).fetchall()
    # The one with 50 % was never stored, for example after a lost connection.
    assert kept == [(1, now + timedelta(minutes=7)), (2, now + timedelta(minutes=2))]
    assert owner.execute(
        "SELECT humidity_checked_until <= %s, last_rejected_at FROM rooms ORDER BY id", [now]
    ).fetchall() == [(True, None), (True, now + timedelta(minutes=8))]


def test_a_small_correction_of_the_clock_loses_nothing(worker_db, owner, now, add, set_clock):
    add((25, 0, 70))
    check_all(worker_db)
    set_clock(-3)
    check_all(worker_db)
    set_clock(5)
    add((-1, -5, 70))
    check_all(worker_db)
    assert found(owner, now) == [(-5, None, 70)]


def test_a_ticket_is_never_closed_before_it_was_opened(worker_db, owner, now, add, set_clock):
    set_clock(120)
    add((-80, -120, 70))
    check_all(worker_db)
    assert found(owner, now) == [(-110, None, 70)]
    set_clock(0)
    check_steady(worker_db)
    set_clock(40)
    add((-1, -40, 50))
    check_all(worker_db)
    assert found(owner, now) == [(-110, -110, 70)]
    times = owner.execute("SELECT time FROM ticket_history ORDER BY id").fetchall()
    assert times == [(now + timedelta(minutes=110),), (now + timedelta(minutes=31),)]


def test_a_person_can_close_a_ticket_from_the_future(
    app, worker_db, owner, now, add, add_user, set_clock
):
    by = log_in(app, add_user("alex", "admin"))
    set_clock(120)
    add((-80, -120, 70))
    check_all(worker_db)
    set_clock(0)
    add((60, 1, 70))
    check_steady(worker_db)
    ticket = tickets.change(app, by, 1, {"version": 1, "status": "closed"})
    assert ticket["closed_at"] == ticket["opened_at"]
    # Only readings after the person count for the next one, although `closed_at` is later.
    set_clock(20)
    add((-1, -20, 70))
    check_all(worker_db)
    assert len(found(owner, now)) == 1
    set_clock(32)
    add((-21, -32, 70))
    check_all(worker_db)
    assert found(owner, now)[1:] == [(-31, None, 70)]


# --- The highest humidity ---


def test_the_highest_humidity_is_from_the_whole_series(worker_db, owner, now, add):
    """After lower limits, the series can be older than what the check looks at."""
    add((400, 391, 80), (380, 370, 60), (369, 330, 64), (329, 1, 62))
    check_all(worker_db)
    owner.execute("UPDATE rooms SET humidity_open_above = 61")
    add((0, 0, 62))
    check_all(worker_db)
    assert found(owner, now) == [(0, None, 64)]


def test_the_highest_humidity_does_not_come_from_before_a_gap(worker_db, owner, now, add):
    add((400, 340, 64), (330, 1, 62))
    check_all(worker_db)
    owner.execute("UPDATE rooms SET humidity_open_above = 61")
    add((0, 0, 62))
    check_all(worker_db)
    assert found(owner, now) == [(0, None, 62)]


def test_the_highest_humidity_does_not_come_from_before_a_person(
    worker_db, owner, now, add, add_user
):
    add_user("alex", "admin")
    add((300, 200, 90))
    check_all(worker_db)
    close_by_person(owner, now, 199.5)
    owner.execute("UPDATE rooms SET humidity_minutes = 180")
    add((199, 100, 70))
    check_all(worker_db)
    owner.execute("UPDATE rooms SET humidity_minutes = 30")
    add((99, 99, 70))
    check_all(worker_db)
    assert found(owner, now)[1:] == [(99, None, 70)]


@pytest.mark.parametrize("late", [61, 45])
def test_a_late_peak_counts_when_the_system_closes_the_ticket(worker_db, owner, now, add, late):
    add((90, late + 1, 70), (late - 1, 40, 70))
    check_all(worker_db)
    add((late, late, 90))
    add((39, 0, 50))
    check_all(worker_db)
    assert found(owner, now) == [(60, 9, 90)]


def test_a_late_peak_counts_when_a_person_closes_the_ticket(
    app, worker_db, owner, now, add, add_user
):
    by = log_in(app, add_user("alex", "admin"))
    add((100, 91, 95), (80, 46, 70), (44, 40, 70))
    check_all(worker_db)
    add((45, 45, 90))
    ticket = tickets.change(app, by, 1, {"version": 1, "status": "closed"})
    assert ticket["highest_humidity"] == 90


def test_the_highest_humidity_stays_without_its_readings(worker_db, owner, now, add):
    add((90, 60, 70), (59, 59, 88))
    check_all(worker_db)
    owner.execute("DELETE FROM readings")
    add((31, 0, 50))
    check_all(worker_db)
    assert found(owner, now) == [(60, 1, 88)]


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
def second(worker_db):
    """Another connection of the worker."""
    parameters = worker_db.info.get_parameters() | {"password": worker_db.info.password}
    with psycopg.connect(**parameters, autocommit=True) as connection:
        yield connection


def test_two_workers_at_the_same_time_open_one_ticket(worker_db, second, owner, now, add):
    add((60, 0, 70))
    with worker_db.transaction():
        check_room(worker_db, 1)
        thread, errors = in_background(lambda: check_room(second, 1))
        wait_for_a_lock(owner)
    thread.join()
    assert errors == []
    assert found(owner, now) == [(30, None, 70)]
    assert owner.execute("SELECT count(*) FROM ticket_history").fetchone() == (1,)


def test_the_database_refuses_a_second_open_ticket(worker_db, owner, now, add):
    add((60, 0, 70))
    check_all(worker_db)
    with pytest.raises(psycopg.errors.UniqueViolation):
        owner.execute(
            "INSERT INTO tickets (room_id, status, opened_at, open_above, close_below, minutes, "
            "highest_humidity) VALUES (1, 'on_hold', now(), 65, 60, 30, 70)"
        )


def test_the_check_does_not_stop_the_storing_of_readings(worker_db, second, now, add):
    add((60, 0, 70))
    with worker_db.transaction():
        check_room(worker_db, 1)
        second.execute("SET lock_timeout = '200ms'")
        second.execute(
            "INSERT INTO readings VALUES (1, now() + interval '1 minute', 20, 50, 87, -66)"
        )


def test_the_system_waits_for_a_person_and_then_leaves_the_closed_ticket_alone(
    app, worker_db, owner, now, add, add_user
):
    by = log_in(app, add_user("alex", "admin"))
    add((100, 60, 70))
    check_all(worker_db)
    add((59, 0, 50))
    with app.transaction():
        tickets.change(app, by, 1, {"version": 1, "status": "closed"})
        thread, errors = in_background(lambda: check_room(worker_db, 1))
        wait_for_a_lock(owner)
    thread.join()
    assert errors == []
    assert owner.execute("SELECT version FROM tickets").fetchall() == [(2,)]
    kinds = owner.execute("SELECT kind, actor_id FROM ticket_history ORDER BY id").fetchall()
    assert kinds == [("opened", None), ("closed", by.user.id)]


def test_a_person_waits_for_the_system_and_gets_a_conflict(
    app, worker_db, owner, now, add, add_user
):
    by = log_in(app, add_user("alex", "admin"))
    add((100, 60, 70))
    check_all(worker_db)
    add((59, 0, 50))
    with worker_db.transaction():
        check_room(worker_db, 1)
        change = {"version": 1, "priority": "high"}
        thread, errors = in_background(lambda: tickets.change(app, by, 1, change))
        wait_for_a_lock(owner)
    thread.join()
    assert [error.code for error in errors] == ["conflict"]
    assert owner.execute("SELECT status, priority FROM tickets").fetchall() == [
        ("closed", "medium")
    ]


# --- All or nothing ---


@pytest.mark.parametrize("table", ["audit_log", "ticket_history", "tickets"])
def test_the_system_changes_nothing_without_an_entry(worker_db, owner, now, add, table):
    add((60, 0, 70))
    owner.execute(f"REVOKE INSERT ON {table} FROM hcr_worker")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        check_all(worker_db)
    for name in ("tickets", "ticket_history", "audit_log"):
        assert owner.execute(f"SELECT count(*) FROM {name}").fetchone() == (0,)  # noqa: S608
    owner.execute(f"GRANT INSERT ON {table} TO hcr_worker")
    check_all(worker_db)  # nothing was lost
    assert found(owner, now) == [(30, None, 70)]


# --- Cheap enough for a Raspberry Pi ---


def test_the_check_never_waits_long(worker_db, owner, now):
    """The worker also has to store the readings."""
    for lock, step in (
        ("LOCK TABLE rooms IN ACCESS EXCLUSIVE MODE", humidity_check.room_ids),
        ("SELECT FROM rooms WHERE id = 1 FOR UPDATE", lambda worker_db: check_room(worker_db, 1)),
        (
            "SELECT FROM rooms WHERE id = 2 FOR UPDATE",
            lambda db: forget_wrong_times(db, WrongTimes(now)),
        ),
    ):
        with owner.transaction():
            owner.execute(lock)
            start = time.monotonic()
            worker_db.execute("SET statement_timeout = '3s'")  # only for the end of a failed test
            with pytest.raises(psycopg.errors.LockNotAvailable):
                step(worker_db)
            assert time.monotonic() - start < 0.8
    with humidity_check._short_transaction(worker_db):
        assert worker_db.execute("SHOW statement_timeout").fetchone() == ("5s",)


def test_the_check_reads_only_the_newest_readings(worker_db, owner, now):
    owner.execute(
        "INSERT INTO readings SELECT room, now() - n * interval '1 minute', 20, 62, 87, -66 "
        "FROM generate_series(1, 30000) AS n, generate_series(1, 2) AS room"
    )
    owner.execute("UPDATE rooms SET humidity_checked_until = now() - interval '90 seconds'")
    owner.execute("ANALYZE readings")
    parameters = {"room": 1, "now": now, "limit": now + timedelta(minutes=5)}
    plan = owner.execute("EXPLAIN " + humidity_check._MARK_READINGS, parameters).fetchall()
    assert "Seq Scan on readings" not in str(plan)
    for query, times in (
        (humidity_check._NEW_READINGS, ["now() - interval '90 seconds'", "now()"]),
        (humidity_check._READINGS_BEFORE, ["now() - interval '45 minutes'", "now()"]),
        (humidity_check._READINGS_BACKWARDS + " LIMIT 50", ["now()"]),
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
        "UPDATE tickets SET status = 'closed', closed_at = opened_at - interval '1 second'",
        "INSERT INTO ticket_history (ticket_id, kind) VALUES (1, 'comment')",
        "INSERT INTO ticket_history (ticket_id, kind) VALUES (1, 'deleted')",
        "INSERT INTO ticket_history (ticket_id, kind, text) VALUES (1, 'changed', 'x')",
        "INSERT INTO ticket_history (ticket_id, kind, text) VALUES (1, 'comment', '')",
    ],
)
def test_the_database_refuses_wrong_values(worker_db, owner, now, add, change):
    add((60, 0, 70))
    check_all(worker_db)
    with pytest.raises(psycopg.errors.CheckViolation):
        owner.execute(change)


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
