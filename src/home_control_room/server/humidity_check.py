"""Compare the readings with the limits of each room, and open and close tickets.

Each room remembers until which reading it was checked. So after an interruption, the check goes
through everything that arrived in the meantime, and the result is the same as without it. No
reading is checked twice.
"""

from collections import Counter
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from home_control_room.server import tickets
from home_control_room.server.humidity import MAX_GAP, PAUSE, Limits, Opening, evaluate
from home_control_room.server.readings import MAX_FUTURE, WrongTimes

# New readings of one room in one transaction: a week, with one reading per minute.
BATCH = 10_000

# The worker also stores the readings, and must never wait long for something else.
_TIMEOUTS = "SET LOCAL lock_timeout = '200ms'; SET LOCAL statement_timeout = '5s'"

_NOW = "SELECT clock_timestamp()"
# The lock stops a second worker, but not the storing of new readings.
_ROOM = """
    SELECT humidity_open_above, humidity_close_below, humidity_minutes, humidity_checked_until,
        humidity_reset_at, humidity_paused_until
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
_WAS_DRY = """
    SELECT EXISTS (SELECT FROM readings
        WHERE room_id = %s AND measured_at > %s AND measured_at < %s AND NOT clock_was_wrong
            AND humidity < %s)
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
    RETURNING room_id
"""
# After the clock was set, the check of a room begins again, without a pause. If the clock was set
# back, the times of the last hours come again. Then only what is later than the old readings of the
# next hour counts. Still later ones are marked as soon as the clock can be trusted.
_BEGIN_AGAIN = """
    UPDATE rooms SET humidity_paused_until = NULL, humidity_reset_at = greatest(%(now)s, (
        SELECT max(measured_at) FROM readings
        WHERE room_id = rooms.id AND NOT clock_was_wrong AND measured_at > %(now)s
            AND measured_at <= %(now)s + interval '1 hour' + %(max_future)s
    ))
"""
# An open ticket keeps its highest humidity: from the readings before the clock was set, if it was
# opened with a clock that was ahead, from those with that clock, and from `meanwhile`. This never
# changes `highest_humidity`, because the audit log has no entry for it. The old readings end at
# `humidity_reset_at`, so the ticket counts from directly after it.
_BEGIN_TICKETS_AGAIN = """
    UPDATE tickets SET counts_from = humidity_reset_at + interval '1 microsecond',
        highest_before = CASE WHEN status <> 'closed' THEN greatest(
            highest_before,
            (%(meanwhile)s::jsonb ->> name)::numeric(4, 1),
            (SELECT max(humidity) FROM readings
                WHERE readings.room_id = tickets.room_id AND NOT clock_was_wrong
                    AND measured_at >= counts_from
                    AND (measured_at <= least(%(now)s, %(until)s) OR measured_at BETWEEN opened_at
                        AND greatest(humidity_checked_until, %(until)s)))
        ) END
    FROM rooms WHERE rooms.id = room_id AND (status <> 'closed' OR counts_from > %(now)s)
"""
# The same after the marking, if something of the room was wrong. All readings since `right_since`
# are right, and also what a person has closed or reopened since then.
_BEGIN_AFTER_WRONG_TIMES = """
    UPDATE rooms SET
        humidity_reset_at = coalesce(
            CASE WHEN closed_at BETWEEN %(right_since)s AND %(now)s THEN closed_at END,
            (SELECT reopened_at FROM tickets WHERE room_id = rooms.id AND status <> 'closed'
                AND reopened_at BETWEEN %(right_since)s AND %(now)s),
            %(right_since)s
        ),
        humidity_paused_until = CASE WHEN closed_at BETWEEN %(right_since)s AND %(now)s
            THEN rooms.humidity_paused_until END
    FROM (SELECT id, humidity_paused_until - %(pause)s AS closed_at FROM rooms) AS pause
    WHERE pause.id = rooms.id AND (
        rooms.id = ANY(%(marked)s) OR humidity_reset_at > %(now)s OR closed_at > %(now)s
        OR EXISTS (SELECT FROM tickets
            WHERE room_id = rooms.id AND status <> 'closed' AND counts_from > %(now)s)
    )
"""
_FORGET_STARTS = """
    UPDATE tickets SET counts_from = %(right_since)s WHERE counts_from > %(now)s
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
    marked = Counter()  # for each room
    with connection.transaction(), connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout = '200ms'")
        for room_id, name in cursor.execute(_LOCK_ROOMS).fetchall():
            parameters = times | {"room": room_id, "real": wrong_times.rejections.get(name)}
            marked[room_id] += cursor.execute(_MARK_READINGS, parameters).rowcount
            cursor.execute(_FORGET_REJECTION, parameters)
        if wrong_times.readings:
            real = map(asdict, wrong_times.readings.values())
            cursor.executemany(_KEEP_READING, real, returning=True)
            marked.subtract(room_id for (room_id,) in _all_rows(cursor))
        cursor.execute(_FORGET_CHECKED, times)
        (now,) = cursor.execute(_NOW).fetchone()  # can be much later than `wrong_times.now`
        parameters = {
            "now": now,
            "right_since": wrong_times.now,
            "pause": PAUSE,
            "marked": [room_id for room_id, count in marked.items() if count > 0],
        }
        cursor.execute(_BEGIN_AFTER_WRONG_TIMES, parameters)
        cursor.execute(_FORGET_STARTS, parameters)
    return marked.total()


def _all_rows(cursor: psycopg.Cursor) -> Iterator[tuple]:
    """Return the rows of all statements of `executemany`."""
    yield from cursor.fetchall()
    while cursor.nextset():
        yield from cursor.fetchall()


def correct_times(
    connection: psycopg.Connection, until: datetime, meanwhile: Mapping[str, float]
) -> None:
    """Begin the check of all rooms again, because somebody has set the clock. Before, it said
    `until`. `meanwhile` has the highest humidity of each room that was stored since then.

    Nobody can know how the old and the new times fit together. So a ticket can open too early or
    late, but every room gets its tickets, and they close. It does no harm to do this twice.
    """
    with _short_transaction(connection):
        connection.execute(_LOCK_ROOMS)
        (now,) = connection.execute(_NOW).fetchone()
        connection.execute(_BEGIN_AGAIN, {"now": now, "max_future": MAX_FUTURE})
        parameters = {"now": now, "until": until, "meanwhile": Jsonb(dict(meanwhile))}
        connection.execute(_BEGIN_TICKETS_AGAIN, parameters)


def check_room(connection: psycopg.Connection, room_id: int, *, batch: int = BATCH) -> bool:
    """Check the new readings of one room. Return whether there may be more."""
    with _short_transaction(connection), connection.cursor(row_factory=dict_row) as cursor:
        room = cursor.execute(_ROOM, [room_id]).fetchone()
        limits = Limits(
            room["humidity_open_above"], room["humidity_close_below"], room["humidity_minutes"]
        )
        checked_until, reset_at = room["humidity_checked_until"], room["humidity_reset_at"]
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
        paused_until = None if ticket else room["humidity_paused_until"]
        if paused_until is not None:
            # `evaluate` itself finds the first dry reading if it is in `series`.
            parameters = [room_id, reset_at, series[0][0], limits.close_below]
            (was_dry,) = connection.execute(_WAS_DRY, parameters).fetchone()
            paused_until = None if was_dry else paused_until
        events = evaluate(
            series,
            limits,
            is_open=ticket is not None,
            checked_until=checked_until,
            only_after=reset_at,
            paused_until=paused_until,
        )
        for event in events:
            if isinstance(event, Opening):
                ticket = tickets.open_for_room(connection, room_id, limits, event)
            else:
                tickets.close(connection, ticket, event.time)
        _set_checked_until(connection, room_id, new[-1][0])
        return len(new) == batch


def _set_checked_until(connection: psycopg.Connection, room_id: int, time: datetime) -> None:
    connection.execute(
        "UPDATE rooms SET humidity_checked_until = %s WHERE id = %s", [time, room_id]
    )
