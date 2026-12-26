"""Compare the readings with the limits of each room, and open and close tickets.

Each room remembers until which reading it was checked. So after an interruption, the check goes
through everything that arrived in the meantime, and the result is the same as without it. No
reading is checked twice.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from datetime import UTC, datetime
from decimal import Decimal

import psycopg
from psycopg.rows import dict_row

from home_control_room.server import tickets
from home_control_room.server.humidity import MAX_GAP, Limits, evaluate
from home_control_room.server.readings import WrongTimes

# New readings of one room in one transaction: a week, with one reading per minute.
BATCH = 10_000
BEGINNING = datetime.min.replace(tzinfo=UTC)

# The worker also stores the readings, and must never wait long for something else.
_TIMEOUTS = "SET LOCAL lock_timeout = '200ms'; SET LOCAL statement_timeout = '5s'"

_NOW = "SELECT clock_timestamp()"
# The lock stops a second worker, but not the storing of new readings.
_ROOM = """
    SELECT humidity_open_above, humidity_close_below, humidity_minutes, humidity_checked_until
    FROM rooms WHERE id = %s FOR NO KEY UPDATE
"""
_NEW_READINGS = """
    SELECT measured_at, humidity FROM readings
    WHERE room_id = %s AND measured_at > %s AND measured_at <= %s AND NOT clock_was_wrong
    ORDER BY measured_at LIMIT %s
"""
_READINGS_BEFORE = """
    SELECT measured_at, humidity FROM readings
    WHERE room_id = %s AND measured_at > %s AND measured_at <= %s AND NOT clock_was_wrong
    ORDER BY measured_at
"""
_READINGS_BACKWARDS = """
    SELECT measured_at, humidity FROM readings
    WHERE room_id = %s AND measured_at <= %s AND NOT clock_was_wrong ORDER BY measured_at DESC
"""
_LOCK_ROOMS = "SELECT id, name FROM rooms ORDER BY id FOR NO KEY UPDATE"
# Readings of a room from later than this are wrong. The clock of a sender may be a little ahead.
# But if the room was already checked until later than now, it has seen the wrong time.
FIRST_WRONG_TIME = """
    CASE WHEN humidity_checked_until > %(now)s::timestamptz THEN %(now)s::timestamptz
        ELSE %(limit)s::timestamptz END
"""
# One search per room, because the primary key starts with the room.
_MARK_READINGS = f"""
    UPDATE readings SET clock_was_wrong = true
    WHERE room_id = %(room)s AND NOT clock_was_wrong
        AND measured_at > (SELECT {FIRST_WRONG_TIME} FROM rooms WHERE id = %(room)s)
"""  # noqa: S608
_KEEP_READING = """
    UPDATE readings SET clock_was_wrong = false FROM rooms
    WHERE rooms.id = room_id AND name = %(room)s AND measured_at = %(measured_at)s
        AND clock_was_wrong AND (temperature, humidity, battery, rssi) = (
            %(temperature)s::numeric(4, 1), %(humidity)s::numeric(4, 1), %(battery)s, %(rssi)s)
"""
_FORGET_CHECKED = """
    UPDATE rooms SET humidity_checked_until = %(now)s WHERE humidity_checked_until > %(now)s
"""
_FORGET_REJECTION = """
    UPDATE rooms SET last_rejected_at = %(real)s
    WHERE id = %(room)s AND last_rejected_at > %(limit)s
"""


@contextmanager
def _short_transaction(connection: psycopg.Connection) -> Iterator[None]:
    with connection.transaction():
        connection.execute(_TIMEOUTS)
        yield


def room_ids(connection: psycopg.Connection) -> list[int]:
    with _short_transaction(connection):
        return [room for (room,) in connection.execute("SELECT id FROM rooms ORDER BY id")]


def check_all(connection: psycopg.Connection) -> None:
    """Check all readings of all rooms. The worker does this in small steps instead."""
    for room_id in room_ids(connection):
        while check_room(connection, room_id):
            pass


def forget_wrong_times(connection: psycopg.Connection, wrong_times: WrongTimes) -> int:
    """Mark all readings with a wrong time. They never count, also when their time comes.

    This is one transaction for all rooms: if only a part was marked, the rest could become the
    past while nothing runs, and open a ticket. So it has no time limit. It returns the number of
    readings.
    """
    times = {"now": wrong_times.now, "limit": wrong_times.limit}
    marked = 0
    with connection.transaction(), connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout = '200ms'")
        for room_id, name in cursor.execute(_LOCK_ROOMS).fetchall():
            parameters = times | {"room": room_id, "real": wrong_times.rejections.get(name)}
            marked += cursor.execute(_MARK_READINGS, parameters).rowcount
            cursor.execute(_FORGET_REJECTION, parameters)
        if wrong_times.readings:
            cursor.executemany(_KEEP_READING, map(asdict, wrong_times.readings.values()))
            marked -= cursor.rowcount
        cursor.execute(_FORGET_CHECKED, times)
    return marked


def check_room(connection: psycopg.Connection, room_id: int, *, batch: int = BATCH) -> bool:
    """Check the new readings of one room. Return whether there may be more."""
    with _short_transaction(connection), connection.cursor(row_factory=dict_row) as cursor:
        room = cursor.execute(_ROOM, [room_id]).fetchone()
        limits = Limits(
            room["humidity_open_above"], room["humidity_close_below"], room["humidity_minutes"]
        )
        checked_until = room["humidity_checked_until"]
        ticket = tickets.lock_open(connection, room_id)
        # Only now: a person can have closed the ticket while this waited for the locks.
        (now,) = connection.execute(_NOW).fetchone()
        if checked_until > now:
            # The clock is wrong now, or it was wrong before. Nobody can know this at once, for
            # example after a start without network, so this waits for `forget_wrong_times`.
            return False
        # Readings can be a few minutes in the future. They wait until it is their time.
        new = connection.execute(_NEW_READINGS, [room_id, checked_until, now, batch]).fetchall()
        if not new:
            return False
        first = checked_until - limits.duration - MAX_GAP
        before = connection.execute(_READINGS_BEFORE, [room_id, first, checked_until]).fetchall()
        series = before + new
        episodes = evaluate(
            series,
            limits,
            is_open=ticket is not None,
            checked_until=checked_until,
            only_after=tickets.last_closed_by_person(
                connection, room_id, after=series[0][0], until=now
            ),
        )
        for episode in episodes:
            if episode.opened_at is not None:
                highest = max(
                    episode.highest,
                    _highest_of_series(connection, room_id, limits, episode.opened_at),
                )
                ticket = tickets.open_for_room(
                    connection, room_id, limits, episode.opened_at, highest
                )
            elif float(episode.highest) > ticket["highest_humidity"]:
                tickets.set_highest(connection, ticket["id"], episode.highest)
            if episode.closed_at is not None:
                tickets.close(connection, ticket, episode.closed_at)
        _set_checked_until(connection, room_id, new[-1][0])
        return len(new) == batch


def _highest_of_series(
    connection: psycopg.Connection, room_id: int, limits: Limits, opened_at: datetime
) -> Decimal:
    """Return the highest humidity of the series that opens a ticket.

    After lower limits, the series can be much longer than the time that a check looks at. This
    goes back until it finds the beginning, but only once for each ticket.
    """
    only_after = tickets.last_closed_by_person(
        connection, room_id, after=BEGINNING, until=opened_at
    )
    highest, next_time = Decimal(0), opened_at
    with connection.cursor(name="series") as cursor:  # loads only as much as needed
        cursor.itersize = 1000
        for time, humidity in cursor.execute(_READINGS_BACKWARDS, [room_id, opened_at]):
            if (
                humidity <= limits.open_above
                or next_time - time >= MAX_GAP
                or (only_after is not None and time <= only_after)
            ):
                break
            highest, next_time = max(highest, humidity), time
    return highest


def _set_checked_until(connection: psycopg.Connection, room_id: int, time: datetime) -> None:
    connection.execute(
        "UPDATE rooms SET humidity_checked_until = %s WHERE id = %s", [time, room_id]
    )
