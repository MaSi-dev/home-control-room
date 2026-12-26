"""The check of the humidity in the database: tickets, history, audit log, locks and time."""

import random
import threading
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import psycopg
import pytest
from support.naive_tickets import expected_tickets, random_readings

from home_control_room.server import accounts, humidity_check, sessions, tickets
from home_control_room.server.humidity import PAUSE, Limits
from home_control_room.server.humidity_check import (
    check_all,
    check_room,
    correct_times,
    forget_wrong_times,
)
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

    rows = owner.execute("SELECT id FROM tickets WHERE room_id = %s ORDER BY id", [room])
    return [
        (minutes(one["opened_at"]), minutes(one["closed_at"]), one["highest_humidity"])
        for one in [tickets.get(owner, ticket_id) for (ticket_id,) in rows]
    ]


def log_in(connection, user):
    """Return a login, as the API has it."""
    with connection.transaction():
        return sessions.Login(user, sessions.create(connection, user.id))


def test_a_ticket_opens_and_closes(worker_db, owner, now, add):
    add((70, 41, 70), (40, 40, 71.5))
    check_all(worker_db)
    assert found(owner, now) == [(49, None, 71.5)]
    row = owner.execute(
        "SELECT number, room_id, status, priority, assignee_id, version, open_above, close_below, "
        "minutes FROM tickets"
    ).fetchone()
    assert row == ("INC-000001", 1, "new", "medium", None, 1, 65, 60, 30)
    add((39, 1, 55), (0, 0, 55))
    check_all(worker_db)
    assert found(owner, now) == [(49, 9, 71.5)]
    assert owner.execute("SELECT status, version FROM tickets").fetchone() == ("closed", 2)

    history = owner.execute(
        "SELECT time, actor_id, kind, changes, text FROM ticket_history ORDER BY id"
    ).fetchall()
    assert history == [
        (now - timedelta(minutes=49), None, "opened", {}, None),
        (now - timedelta(minutes=9), None, "closed", {"status": ["new", "closed"]}, None),
    ]
    details = {"number": "INC-000001", "room": "bathroom"}
    closing = {"changes": {"status": ["new", "closed"]}, "highest_humidity": 71.5}
    log = owner.execute("SELECT actor_id, action, target, details FROM audit_log ORDER BY id")
    assert log.fetchall() == [
        (None, "ticket.opened", "ticket:1", details),
        (None, "ticket.closed", "ticket:1", details | closing),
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
    assert found(owner, now) == [(179, 119, 80.5), (71, None, 66)]
    assert found(owner, now, room=2) == found(owner, now)


@pytest.mark.parametrize("batch", [1, 3, 20, 100])
def test_a_long_backlog_is_checked_in_parts(worker_db, owner, now, add, batch):
    add((200, 160, 70), (159, 100, 50), (99, 60, 66))
    count = 1
    while check_room(worker_db, 1, batch=batch):
        count += 1
    assert count == 141 // batch + 1
    assert found(owner, now) == [(179, 129, 70), (71, None, 66)]


def test_the_highest_humidity_of_an_open_ticket_grows_without_a_new_version(
    worker_db, owner, now, add
):
    add((60, 20, 70))
    check_all(worker_db)
    add((19, 19, 77), (18, 10, 62))
    check_all(worker_db)
    assert found(owner, now) == [(39, None, 77)]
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
    assert found(owner, now) == [(24, None, 62)]
    assert found(owner, now, room=2) == []
    owner.execute("UPDATE rooms SET humidity_open_above = 95, humidity_close_below = 90")
    owner.execute("INSERT INTO readings VALUES (1, now(), 20, 62, 87, -66)")
    check_all(worker_db)
    (status, *limits) = owner.execute(
        "SELECT status, open_above, close_below, minutes FROM tickets"
    ).fetchone()
    assert (status, limits) == ("closed", [61.5, 50, 45])


def test_late_readings_count_for_the_average_but_are_not_checked_themselves(
    worker_db, owner, now, add
):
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
    add((18, -4, 70))  # with the last ones, it would be long enough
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
    assert found(owner, now) == [(79, None, 70)]
    assert found(owner, now, room=2) == []
    add((31, 0, 50))
    check_all(worker_db)
    assert found(owner, now) == [(79, 1, 70)]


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
        # But they count for the average of the next one.
        connection.execute("INSERT INTO readings VALUES (1, clock_timestamp(), 20, 70, 87, -66)")
        check_all(connection)
        assert connection.execute("SELECT count(*) FROM tickets").fetchone() == (1,)


# --- The update of a database that already has tickets ---


def test_tickets_from_before_the_reopening_stay_and_can_be_reopened(
    migrated_database, database_url
):
    """The first fixture creates the role of the programs, which belongs to the whole server."""
    steps = load_migrations()
    number = next(i for i, step in enumerate(steps) if "reopened_at" in step.script)
    with psycopg.connect(database_url, autocommit=True) as connection:
        migrate(connection, steps[:number])
        connection.execute("SET search_path = hcr")
        connection.execute("INSERT INTO rooms (name) VALUES ('bathroom'), ('bedroom'), ('attic')")
        connection.execute(
            "INSERT INTO users (username, display_name, role, password_hash, must_change_password) "
            "VALUES ('alex', 'Alex', 'admin', 'invented hash', false)"
        )
        connection.execute(
            "INSERT INTO tickets (room_id, status, opened_at, closed_at, open_above, close_below, "
            "minutes, highest_humidity) VALUES "
            "(1, 'closed', now() - interval '3 days', now() - interval '2 days', 65, 60, 30, 80), "
            "(2, 'on_hold', now() - interval '3 days', NULL, 70, 50, 45, 90), "
            "(2, 'closed', now() - interval '9 days', now() - interval '8 days', 65, 60, 30, 80), "
            "(3, 'closed', now() - interval '9 days', now() - interval '8 days', 65, 60, 30, 80), "
            "(3, 'closed', now() - interval '7 days', now() - interval '6 days', 65, 60, 30, 80)"
        )
        connection.execute(
            "INSERT INTO ticket_history (ticket_id, kind, text, actor_id, time) VALUES "
            "(1, 'opened', NULL, NULL, now()), (1, 'comment', 'invented comment', 1, now()), "
            "(1, 'closed', NULL, NULL, '2030-01-05Z'), (1, 'changed', NULL, 1, now()), "
            "(2, 'opened', NULL, NULL, now()), (2, 'changed', NULL, 1, now()), "
            # The last entry counts, although the clock was wrong and another time is later.
            "(3, 'closed', NULL, 1, '2030-01-05Z'), (3, 'closed', NULL, NULL, '2030-01-04Z'), "
            "(4, 'closed', NULL, NULL, '2030-01-05Z'), (5, 'closed', NULL, 1, '2030-01-04Z')"
        )
        everything = (
            "SELECT (SELECT json_agg(to_jsonb(t) - 'reopened_at' - 'counts_from' ORDER BY id) "
            "FROM tickets t)::text, "
            "(SELECT json_agg(h ORDER BY id) FROM ticket_history h)::text"
        )
        before = connection.execute(everything).fetchone()
        migrate(connection, steps)
        assert connection.execute(everything).fetchone() == before
        assert connection.execute(
            "SELECT humidity_reset_at, humidity_paused_until FROM rooms ORDER BY id"
        ).fetchall() == [
            (None, None),
            (None, None),
            (datetime(2030, 1, 4, tzinfo=UTC), datetime(2030, 1, 4, 12, tzinfo=UTC)),
        ]
        assert [tickets.get(connection, number)["reopened_at"] for number in (1, 2)] == [None] * 2
        assert connection.execute(
            "SELECT opened_at - counts_from FROM tickets WHERE id <= 2 ORDER BY id"
        ).fetchall() == [(timedelta(minutes=30),), (timedelta(minutes=45),)]
        by = log_in(connection, accounts.all_users(connection)[0])
        ticket = tickets.reopen(connection, by, 1, version=1, reason="Still damp")
        assert (ticket["status"], len(ticket["history"])) == ("in_progress", 5)


# --- Closed by a person ---


# `tickets.change` and `tickets.reopen` can only do this now, so these write the same as they do.


def close_by_person(owner, now, minutes_ago, room=1):
    time = now - timedelta(minutes=minutes_ago)
    owner.execute(
        f"UPDATE tickets SET {tickets._CLOSING} "  # noqa: S608
        "WHERE room_id = %(room)s AND status <> 'closed'",
        {"time": time, "room": room},
    )
    owner.execute(
        "UPDATE rooms SET humidity_reset_at = %s, humidity_paused_until = %s WHERE id = %s",
        [time, time + PAUSE, room],
    )


def close_by_system(worker_db, now, minutes_ago, room=1):
    with worker_db.transaction():
        ticket = tickets.lock_open(worker_db, room)
        tickets.close(worker_db, ticket, now - timedelta(minutes=minutes_ago))


def reopen(owner, now, minutes_ago, ticket=1):
    time = now - timedelta(minutes=minutes_ago)
    owner.execute(
        "UPDATE tickets SET status = 'in_progress', closed_at = NULL, reopened_at = %s "
        "WHERE id = %s",
        [time, ticket],
    )
    owner.execute(
        "UPDATE rooms SET humidity_reset_at = %s, humidity_paused_until = NULL "
        "WHERE id = (SELECT room_id FROM tickets WHERE id = %s)",
        [time, ticket],
    )


@pytest.fixture
def closed(worker_db, owner, now, add, add_user):
    """A ticket that Alex closed 899.5 minutes ago, more than 12 hours."""
    add_user("alex", "admin")
    add((1000, 900, 70))
    check_all(worker_db)
    close_by_person(owner, now, 899.5)


def test_a_room_that_stays_humid_gets_no_new_ticket_for_12_hours(
    worker_db, owner, now, add, closed
):
    add((899, 180, 70))
    check_all(worker_db)
    assert found(owner, now)[1:] == []
    add((179, 179, 70))  # 720.5 minutes after the closing
    check_all(worker_db)
    assert found(owner, now)[1:] == [(179, None, 70)]


@pytest.mark.parametrize("step", [1, 45, 2000])
def test_a_dry_time_allows_a_new_ticket(worker_db, owner, now, add, closed, step):
    """Also if it was already checked, long before the new ticket."""
    parts = [(899, 899, 59.9), (898, 750, 64), (749, 700, 70)]
    for first, last, humidity in parts:
        for minute in range(first, last - 1, -step):
            add((minute, max(minute - step + 1, last), humidity))
            check_all(worker_db)
    # With 5 readings of 70 %, the average is exactly 65 %. With 6, it is above the limit.
    assert found(owner, now)[1:] == [(744, None, 70)]


def test_opening_the_window_after_a_person_opens_no_ticket(worker_db, owner, now, add, closed):
    """The room was humid until then, but only readings from the first dry one on count."""
    add((899, 800, 90), (799, 799, 59.9), (798, 760, 50))
    check_all(worker_db)
    assert found(owner, now)[1:] == []


@pytest.mark.parametrize("step", [1, 7, 2000])
def test_the_average_begins_with_the_first_dry_reading_also_after_12_hours(
    worker_db, owner, now, add, closed, step
):
    """The dry reading is 5 minutes before the end of the 12 hours."""
    add((899, 186, 90))
    check_all(worker_db)
    parts = {185: 59.9}
    for first in range(185, 99, -step):
        for minute in range(first, max(first - step, 99), -1):
            add((minute, minute, parts.get(minute, 70)))
        check_all(worker_db)
    assert found(owner, now)[1:] == [(164, None, 70)]


def test_exactly_the_lower_limit_is_not_dry(worker_db, owner, now, add, closed):
    add((899, 800, 70), (799, 790, 60), (789, 700, 70))
    check_all(worker_db)
    assert found(owner, now)[1:] == []


def test_only_readings_after_a_person_count_for_the_next_ticket(worker_db, owner, now, add, closed):
    add((899, 899, 50), (898, 879, 70))
    check_all(worker_db)
    assert found(owner, now)[1:] == []
    add((878, 878, 70))
    check_all(worker_db)
    assert found(owner, now)[1:] == [(878, None, 70)]


def test_a_reading_from_a_wrong_clock_is_not_dry(worker_db, owner, now, add, closed):
    add((899, 850, 70), (849, 849, 50))
    owner.execute("UPDATE readings SET clock_was_wrong = true WHERE humidity = 50")
    add((848, 780, 70))
    check_all(worker_db)
    add((779, 700, 70))  # now the marked one is too old for the average
    check_all(worker_db)
    assert found(owner, now)[1:] == []


def test_a_person_has_no_effect_after_the_system_closed_the_next_ticket(
    worker_db, owner, now, add, closed
):
    add((899, 899, 50), (898, 850, 70), (849, 800, 50))
    check_all(worker_db)
    assert found(owner, now)[1:] == [(878, 819, 70)]
    # With the new limits, the room was never dry since the person closed the first ticket.
    owner.execute("UPDATE rooms SET humidity_open_above = 45, humidity_close_below = 40")
    add((799, 799, 50))
    check_all(worker_db)
    assert found(owner, now)[2:] == [(799, None, 50)]


def test_after_the_system_closed_a_ticket_older_readings_count(worker_db, owner, now, add):
    add((100, 40, 70))
    check_all(worker_db)
    close_by_system(worker_db, now, 39.5)
    add((39, 39, 70))
    check_all(worker_db)
    assert found(owner, now)[1:] == [(39, None, 70)]


def test_the_same_result_if_the_worker_did_not_run_when_the_person_closed(
    worker_db, owner, now, add, add_user
):
    add_user("alex", "admin")
    add((1000, 960, 70))
    check_all(worker_db)
    add((959, 0, 70))
    close_by_person(owner, now, 899.5)
    check_all(worker_db)
    assert found(owner, now)[1:] == [(179, None, 70)]


# --- Reopened by a person ---


def test_only_readings_after_the_reopening_close_a_ticket(worker_db, owner, now, add, closed):
    add((899, 850, 50))
    check_all(worker_db)
    reopen(owner, now, 849.5)
    add((849, 820, 50))
    check_all(worker_db)
    assert found(owner, now) == [(979, None, 70)]
    add((819, 819, 50))
    check_all(worker_db)
    assert found(owner, now) == [(979, 819, 70)]
    assert owner.execute("SELECT status FROM tickets").fetchall() == [("closed",)]


def test_after_a_reopening_the_highest_humidity_is_from_the_first_opening_on(
    worker_db, owner, now, add, closed
):
    """So also from the time while the ticket was closed."""
    add((899, 850, 90))
    check_all(worker_db)
    assert found(owner, now) == [(979, 899.5, 70)]
    reopen(owner, now, 849.5)
    add((849, 800, 71))
    check_all(worker_db)
    assert found(owner, now) == [(979, None, 90)]
    add((799, 700, 50))
    check_all(worker_db)
    assert found(owner, now) == [(979, 769, 90)]


def test_the_reopening_itself_notes_its_time(app, worker_db, owner, now, add, add_user, set_clock):
    by = log_in(app, add_user("alex", "admin"))
    add((200, 150, 70), (149, 60, 50))
    check_all(worker_db)
    tickets.reopen(app, by, 1, version=2, reason="Still damp")
    add((59, 0, 50), (-1, -40, 50))
    set_clock(29)
    check_all(worker_db)
    assert found(owner, now) == [(179, None, 70)]
    set_clock(40)
    check_all(worker_db)
    (ticket,) = found(owner, now)
    assert -32 <= ticket[1] <= -30


def test_an_interruption_during_the_reopening_changes_nothing(worker_db, owner, now, add, closed):
    add((899, 850, 90), (849, 700, 50))
    reopen(owner, now, 829.5)
    check_all(worker_db)
    assert found(owner, now) == [(979, 799, 90)]


@pytest.mark.parametrize("by_person", [True, False])
def test_the_newest_closing_of_a_reopened_ticket_decides(
    worker_db, owner, now, add, closed, by_person
):
    add((899, 899, 50), (898, 890, 70))  # dry after the first closing
    check_all(worker_db)
    reopen(owner, now, 889.5)
    add((889, 851, 70))
    check_all(worker_db)
    if by_person:
        close_by_person(owner, now, 850.5)
    else:
        close_by_system(worker_db, now, 850.5)
    add((850, 131, 70))
    check_all(worker_db)
    assert found(owner, now)[1:] == ([] if by_person else [(850, None, 70)])
    add((130, 130, 70))  # 720.5 minutes after the second closing
    check_all(worker_db)
    assert len(found(owner, now)) == 2


def test_a_ticket_that_was_reopened_in_the_future_can_still_close(
    worker_db, owner, now, add, closed, set_clock
):
    reopen(owner, now, -YEAR)
    set_clock(0)
    check_steady(worker_db)
    add((-1, -31, 50))
    set_clock(31)
    check_all(worker_db)
    assert owner.execute("SELECT status, closed_at = reopened_at FROM tickets").fetchall() == [
        ("closed", True)
    ]


# --- Random days ---


@pytest.mark.parametrize("seed", range(16))
def test_interruptions_and_people_do_not_change_the_result(worker_db, owner, now, add_user, seed):
    """Compare with the simplest possible program, which checks each reading at once."""
    add_user("alex", "admin")
    rng = random.Random(seed)  # noqa: S311
    limits = Limits(Decimal(65), Decimal(60), rng.choice([5, 30, 30, 30, 120]))
    owner.execute(
        "UPDATE rooms SET humidity_minutes = %s, humidity_checked_until = %s",
        [limits.minutes, now - timedelta(days=3)],
    )
    some = random_readings(rng, now - timedelta(hours=49), 48, Decimal)
    actions = sorted(
        (rng.choice(some)[0] + timedelta(seconds=0.1), rng.choice(["close", "close", "reopen"]))
        for _ in range(rng.choice([3, 10, 30]))
    )
    expected, actions = expected_tickets(some, limits, actions)

    # The first worker often runs. The second one only runs when a person needs the ticket.
    for room, stops, batch in ((1, 40, rng.choice([20, 100])), (2, 0, rng.choice([50, 10_000]))):
        times = [(rng.choice(some)[0], "nothing") for _ in range(stops)]
        waiting = list(some)
        for until, action in sorted([*times, *actions, (now, "nothing")]):
            count = sum(one[0] <= until for one in waiting)
            owner.execute(
                "INSERT INTO readings SELECT %s, *, 87, -66 FROM ROWS FROM "
                "(unnest(%s::timestamptz[]), unnest(array_fill(20, ARRAY[%s])), "
                "unnest(%s::numeric[]))",
                [room, [one[0] for one in waiting[:count]], count,
                 [one[1] for one in waiting[:count]]],
            )  # fmt: skip
            del waiting[:count]
            while check_room(worker_db, room, batch=batch):
                pass
            ago = (now - until) / timedelta(minutes=1)
            if action == "close":
                close_by_person(owner, now, ago, room)
            elif action == "reopen":
                (newest,) = owner.execute(
                    "SELECT max(id) FROM tickets WHERE room_id = %s", [room]
                ).fetchone()
                reopen(owner, now, ago, newest)
        assert [
            (one["opened_at"], one["closed_at"], one["reopened_at"], one["highest_humidity"])
            for one in reversed(tickets.page(owner, "all", limit=200, before=None))
            if one["room_id"] == room
        ] == [(one.opened, one.closed, one.reopened, float(one.highest)) for one in expected]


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
    assert found(owner, now) == [(79, None, 70)]
    add((16, 16, 62))
    check_all(worker_db)
    assert found(owner, now) == [(79, 16, 70)]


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
    assert wrong == [(69 - ahead, 19 - ahead, 70)]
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


def test_a_closing_in_the_future_does_not_stop_the_tickets_for_longer_than_12_hours(
    worker_db, owner, now, add, closed, set_clock
):
    """A person closed the ticket while the clock was ahead, and the worker did not notice it."""
    owner.execute("UPDATE tickets SET status = 'new', closed_at = NULL")
    close_by_person(owner, now, -YEAR)
    set_clock(0)
    add((60, 0, 70))
    check_all(worker_db)
    check_steady(worker_db)
    add((-1, -730, 70))
    set_clock(719)
    check_all(worker_db)
    assert found(owner, now)[1:] == []
    set_clock(730)
    check_all(worker_db)
    assert found(owner, now)[1:] == [(-720, None, 70)]


def test_an_automatic_closing_from_a_wrong_time_does_not_end_the_pause(
    app, worker_db, owner, now, add, add_user, set_clock
):
    """Its time is later than the one of the person, but the person was the last one."""
    by = log_in(app, add_user("alex", "admin"))
    set_clock(240)
    add((-100, -140, 74), (-141, -240, 50))
    check_all(worker_db)
    assert found(owner, now) == [(-121, -171, 74)]
    set_clock(0)
    check_steady(worker_db)
    owner.execute("DELETE FROM readings")  # only to use their times again
    add((60, 1, 74), (0, 0, 74))
    owner.execute("UPDATE rooms SET humidity_checked_until = %s", [now - timedelta(minutes=30)])
    check_all(worker_db)
    assert len(found(owner, now)) == 2
    tickets.change(app, by, 2, {"version": 1, "status": "closed"})  # at minute 0
    add((-1, -730, 74))
    for minute in (111, 300, 719):
        set_clock(minute)
        check_all(worker_db)
        assert len(found(owner, now)) == 2
    set_clock(730)
    check_all(worker_db)
    assert len(found(owner, now)) == 3


@pytest.mark.parametrize("behind", [60, 13 * 60, YEAR])
def test_the_pause_stays_when_the_clock_was_behind(
    worker_db, owner, now, add, closed, set_clock, behind
):
    """A person closed the ticket 10 minutes before somebody set the clock forward to now."""
    old_now = now - timedelta(minutes=behind)
    close_by_person(owner, old_now, 10)
    # In the other room, it was before the computer started, so the time was right.
    close_by_person(owner, old_now, 180, room=2)
    correct_times(
        worker_db,
        timedelta(minutes=behind),
        since=old_now - timedelta(hours=2),
        until=old_now,
    )
    closings = [now - timedelta(minutes=10), old_now - timedelta(hours=3)]
    rooms = owner.execute("SELECT humidity_reset_at, humidity_paused_until FROM rooms ORDER BY id")
    assert rooms.fetchall() == [(time, time + PAUSE) for time in closings]
    set_clock(709)
    add((9, -720, 70))
    check_all(worker_db)
    assert found(owner, now)[1:] == []
    set_clock(720)
    check_all(worker_db)
    assert found(owner, now)[1:] == [(-710, None, 70)]


def test_the_pause_does_not_get_longer_when_the_clock_was_ahead(worker_db, owner, now):
    past, future = now - timedelta(hours=1), now + timedelta(minutes=40)
    owner.execute(
        "UPDATE rooms SET humidity_reset_at = CASE id WHEN 1 THEN %s ELSE %s END", [past, future]
    )
    correct_times(
        worker_db,
        -timedelta(hours=1),
        since=now - timedelta(days=1),
        until=now + timedelta(hours=1),
    )
    rows = owner.execute("SELECT humidity_reset_at FROM rooms ORDER BY id").fetchall()
    assert rows == [(past,), (now,)]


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
    add((18, 0, 70))
    check_all(worker_db)
    set_clock(-3)
    check_all(worker_db)
    set_clock(5)
    add((-1, -5, 70))
    check_all(worker_db)
    assert found(owner, now) == [(-3, None, 70)]


def test_a_ticket_is_never_closed_before_it_was_opened(worker_db, owner, now, add, set_clock):
    set_clock(120)
    add((-80, -120, 70))
    check_all(worker_db)
    assert found(owner, now) == [(-101, None, 70)]
    set_clock(0)
    check_steady(worker_db)
    set_clock(40)
    add((-1, -40, 50))
    check_all(worker_db)
    assert found(owner, now) == [(-101, -101, 70)]
    times = owner.execute("SELECT time FROM ticket_history ORDER BY id").fetchall()
    assert times == [(now + timedelta(minutes=101),), (now + timedelta(minutes=31),)]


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
    set_clock(21)
    add((-1, -1, 50), (-2, -21, 70))
    check_all(worker_db)
    assert len(found(owner, now)) == 1
    set_clock(32)
    add((-22, -32, 70))
    check_all(worker_db)
    assert found(owner, now)[1:] == [(-22, None, 70)]


# --- The highest humidity ---


def test_the_highest_humidity_is_from_the_time_that_opened_the_ticket(worker_db, owner, now, add):
    """After lower limits, the room can be above them for a long time already."""
    add((100, 30, 64), (29, 29, 63), (28, 1, 62))
    check_all(worker_db)
    owner.execute("UPDATE rooms SET humidity_open_above = 61")
    add((0, 0, 62))
    check_all(worker_db)
    assert found(owner, now) == [(0, None, 63)]


def test_the_highest_humidity_does_not_come_from_before_a_person(
    worker_db, owner, now, add, add_user
):
    add_user("alex", "admin")
    add((200, 100, 90))
    check_all(worker_db)
    close_by_person(owner, now, 99.5)
    add((99, 99, 50), (98, 70, 70))
    check_all(worker_db)
    # Less than 30 minutes after the 90 % and the person.
    assert found(owner, now)[1:] == [(78, None, 70)]
    add((69, 30, 50))
    check_all(worker_db)
    assert found(owner, now)[1:] == [(78, 39, 70)]


@pytest.mark.parametrize("late", [80, 45])  # before and after the opening
def test_a_late_peak_counts_when_the_system_closes_the_ticket(worker_db, owner, now, add, late):
    add((90, late + 1, 70), (late - 1, 40, 70))
    check_all(worker_db)
    add((late, late, 90))
    add((39, 0, 50))
    check_all(worker_db)
    assert found(owner, now) == [(69, 9, 90)]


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
    """Those that opened it are the only ones that nobody can lose."""
    add((90, 80, 70), (79, 79, 88), (78, 60, 70))
    check_all(worker_db)
    owner.execute("DELETE FROM readings")
    add((31, 0, 50))
    check_all(worker_db)
    assert found(owner, now) == [(69, 1, 88)]


@pytest.mark.parametrize("by_person", [True, False])
def test_the_closing_uses_the_same_readings_as_the_opening(
    app, worker_db, owner, now, add, add_user, by_person
):
    """After a person, the 91 % from before the first dry reading must never come back."""
    by = log_in(app, add_user("alex", "admin"))
    add((200, 100, 70))
    check_all(worker_db)
    close_by_person(owner, now, 99.5)
    add((99, 92, 91), (91, 91, 55), (90, 70, 70))
    check_all(worker_db)
    assert [highest for *_, highest in found(owner, now)] == [70, 70]
    if by_person:
        tickets.change(app, by, 2, {"version": 1, "status": "closed"})
    else:
        add((69, 30, 50))
        check_all(worker_db)
    assert [highest for *_, highest in found(owner, now)] == [70, 70]
    entry = owner.execute(
        "SELECT target, details->'highest_humidity' FROM audit_log "
        "WHERE action = 'ticket.closed' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert entry == ("ticket:2", 70)


def test_nothing_is_stored_before_the_closing(worker_db, owner, now, add):
    """So nothing changes without an entry in the audit log."""
    add((90, 60, 70))
    check_all(worker_db)
    ticket = "SELECT to_jsonb(tickets)::text FROM tickets"
    before = owner.execute(ticket).fetchone()
    add((59, 40, 88))
    check_all(worker_db)
    assert owner.execute(ticket).fetchone() == before
    assert found(owner, now) == [(69, None, 88)]


def test_a_reading_from_a_wrong_clock_is_never_the_highest(worker_db, owner, now, add):
    add((90, 60, 70), (59, 59, 88))
    check_all(worker_db)
    owner.execute("UPDATE readings SET clock_was_wrong = true WHERE humidity = 88")
    assert found(owner, now) == [(69, None, 70)]
    add((58, 0, 50))
    check_all(worker_db)
    assert found(owner, now) == [(69, 28, 70)]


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


def another(connection):
    parameters = connection.info.get_parameters() | {"password": connection.info.password}
    return psycopg.connect(**parameters, autocommit=True)


@pytest.fixture
def second(worker_db):
    """Another connection of the worker."""
    with another(worker_db) as connection:
        yield connection


def test_two_workers_at_the_same_time_open_one_ticket(worker_db, second, owner, now, add):
    add((60, 0, 70))
    with worker_db.transaction():
        check_room(worker_db, 1)
        thread, errors = in_background(lambda: check_room(second, 1))
        wait_for_a_lock(owner)
    thread.join()
    assert errors == []
    assert found(owner, now) == [(39, None, 70)]
    assert owner.execute("SELECT count(*) FROM ticket_history").fetchone() == (1,)


def test_the_database_refuses_a_second_open_ticket(worker_db, owner, now, add):
    add((60, 0, 70))
    check_all(worker_db)
    with pytest.raises(psycopg.errors.UniqueViolation):
        owner.execute(
            "INSERT INTO tickets (room_id, status, opened_at, counts_from, open_above, "
            "close_below, minutes, highest_humidity) "
            "VALUES (1, 'on_hold', now(), now(), 65, 60, 30, 70)"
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


def in_the_background_reopen(connection, by):
    return in_background(lambda: tickets.reopen(connection, by, 1, version=2, reason="Still damp"))


def test_the_worker_opens_a_ticket_while_a_person_reopens_an_older_one(
    app, worker_db, owner, now, add, add_user
):
    by = log_in(app, add_user("alex", "admin"))
    add((200, 150, 70), (149, 100, 50))
    check_all(worker_db)
    add((60, 0, 70))
    with worker_db.transaction():
        check_room(worker_db, 1)
        thread, errors = in_the_background_reopen(app, by)
        wait_for_a_lock(owner)
    thread.join()
    assert [error.code for error in errors] == ["room_has_open_ticket"]
    assert found(owner, now) == [(179, 119, 70), (39, None, 70)]


def test_a_person_reopens_a_ticket_while_the_worker_would_open_another(
    app, worker_db, owner, now, add, add_user
):
    by = log_in(app, add_user("alex", "admin"))
    add((200, 150, 70), (149, 100, 50))
    check_all(worker_db)
    add((60, 0, 70))
    with app.transaction():
        tickets.reopen(app, by, 1, version=2, reason="Still damp")
        thread, errors = in_background(lambda: check_room(worker_db, 1))
        wait_for_a_lock(owner)
    thread.join()
    assert errors == []
    assert found(owner, now) == [(179, None, 70)]


def test_two_people_reopen_a_ticket_only_once(app, worker_db, owner, now, add, add_user):
    by = log_in(app, add_user("alex", "admin"))
    add((200, 150, 70), (149, 100, 50))
    check_all(worker_db)
    with another(app) as second:
        with app.transaction():
            tickets.reopen(app, by, 1, version=2, reason="Still damp")
            thread, errors = in_the_background_reopen(second, by)
            wait_for_a_lock(owner)
        thread.join()
    assert [error.code for error in errors] == ["conflict"]
    kinds = owner.execute("SELECT kind FROM ticket_history ORDER BY id").fetchall()
    assert kinds == [("opened",), ("closed",), ("reopened",)]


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
    assert found(owner, now) == [(39, None, 70)]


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
    for query, *values in (
        (humidity_check._NEW_READINGS, "now() - interval '90 seconds'", "now()", 10_000),
        (humidity_check._READINGS_BEFORE, "now() - interval '45 minutes'", "now()"),
        (humidity_check._WAS_DRY, "now() - interval '12 hours'", "now()", 60),
    ):
        plan = "\n".join(
            row[0]
            for row in owner.execute(
                "EXPLAIN (ANALYZE, COSTS OFF, TIMING OFF) "
                + query.replace("%s", "{}").format(1, *values)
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
        "INSERT INTO ticket_history (ticket_id, kind) VALUES (1, 'reopened')",
        "INSERT INTO ticket_history (ticket_id, kind, text) VALUES (1, 'closed', 'x')",
        "UPDATE tickets SET status = 'closed', closed_at = opened_at, "
        "reopened_at = opened_at + interval '1 second'",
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
            "INSERT INTO tickets (id, room_id, status, opened_at, counts_from, closed_at, "
            "open_above, close_below, minutes, highest_humidity) OVERRIDING SYSTEM VALUE "
            "VALUES (%s, 1, 'closed', now(), now(), now(), 65, 60, 30, 70)",
            [ticket_id],
        )
    numbers = [row[0] for row in owner.execute("SELECT number FROM tickets ORDER BY id")]
    assert numbers == ["INC-000001", "INC-999999", "INC-1000000"]
