"""Compare the readings with the limits of each room, and open and close tickets.

Each room remembers until which reading it was checked. So after an interruption, the check goes
through everything that arrived in the meantime, and the result is the same as without it. No
reading is checked twice.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta

import psycopg
from psycopg.rows import dict_row

from home_control_room.server import readings, tickets
from home_control_room.server.humidity import MAX_GAP, PAUSE, Limits, Opening, evaluate

# New readings of one room in one transaction: a week, with one reading per minute.
BATCH = 10_000

# The worker also stores the readings, and must never wait long for something else.
_TIMEOUTS = "SET LOCAL lock_timeout = '200ms'; SET LOCAL statement_timeout = '5s'"

_NOW = "SELECT clock_timestamp()"
# The lock stops a second worker, but not the storing of new readings.
_ROOM = """
    SELECT humidity_open_above, humidity_close_below, humidity_minutes, humidity_checked_until,
        humidity_reset_at, humidity_paused_until, humidity_mixed_until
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
_LOCK_ROOMS = """
    SELECT id, humidity_checked_until > %(now)s FROM rooms ORDER BY id FOR NO KEY UPDATE
"""
# One search per room, because the primary key starts with the room.
_MARK_READINGS = """
    UPDATE readings SET clock_was_wrong = true
    WHERE room_id = %(room)s AND measured_at > %(limit)s AND NOT clock_was_wrong
"""
# If the room was dry since the closing by a person, the pause is over. This must be stored before
# the times of the readings and of the closing do not fit together any more. Readings that wait for
# their time do not count yet.
_END_PAUSES = """
    UPDATE rooms SET humidity_paused_until = NULL,
        humidity_reset_at = first_dry - interval '1 microsecond' -- so that this reading counts
    FROM rooms AS same CROSS JOIN LATERAL (
        SELECT min(measured_at) AS first_dry FROM readings
        WHERE room_id = same.id AND measured_at > same.humidity_reset_at
            AND measured_at <= greatest(same.humidity_checked_until, %(until)s)
            AND NOT clock_was_wrong AND humidity < same.humidity_close_below
    ) AS dry
    WHERE same.id = rooms.id AND rooms.humidity_paused_until IS NOT NULL AND first_dry IS NOT NULL
"""
_MOVE_RESETS = """
    UPDATE rooms SET humidity_reset_at = humidity_reset_at + %(by)s
    WHERE humidity_reset_at BETWEEN %(since)s AND %(until)s
"""
# The closing was 12 hours before the end of the pause.
_MOVE_PAUSES = """
    UPDATE rooms SET humidity_paused_until = humidity_paused_until + %(by)s,
        humidity_reset_at = greatest(humidity_reset_at, humidity_paused_until - %(pause)s + %(by)s)
    WHERE humidity_paused_until - %(pause)s BETWEEN %(since)s AND %(until)s
"""
_SHORTEN_PAUSES = """
    UPDATE rooms SET humidity_paused_until = %(now)s + %(pause)s
    WHERE humidity_paused_until > %(now)s + %(pause)s
"""
_SET_RESETS_BACK = f"""
    UPDATE rooms SET humidity_reset_at = {tickets.RESET_AT.format("%(now)s")}
    WHERE humidity_reset_at > %(now)s
"""  # noqa: S608
# The times of the last hours come again. Readings from later than one hour are marked as wrong when
# the clock was steady for that long. The others are mixed with the new ones.
_NOTE_MIXED_READINGS = """
    UPDATE rooms SET humidity_mixed_until = (
        SELECT max(measured_at) FROM readings
        WHERE room_id = rooms.id AND NOT clock_was_wrong
            AND measured_at > %(now)s AND measured_at <= %(now)s + interval '1 hour' + %(future)s
    )
"""
# The highest humidity of a ticket counts from now on. There can be older readings with a later
# time, from before the ticket. So it begins after the last one that would change the value.
_SET_TICKETS_BACK = """
    UPDATE tickets SET counts_from = greatest(%(now)s, (
        SELECT max(measured_at) + interval '1 microsecond' FROM readings
        WHERE readings.room_id = tickets.room_id AND NOT clock_was_wrong
            AND measured_at > %(now)s AND measured_at < counts_from
            AND humidity > highest_humidity
    ))
    WHERE counts_from > %(now)s
"""
_FORGET_CHECKED = """
    UPDATE rooms SET humidity_checked_until = %(now)s WHERE humidity_checked_until > %(now)s
"""
_FORGET_REJECTIONS = "UPDATE rooms SET last_rejected_at = NULL WHERE last_rejected_at > %(limit)s"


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


def forget_wrong_times(connection: psycopg.Connection, now: datetime) -> int:
    """Mark all readings from the future as wrong. They never count, also when their time comes.

    They were stored while the clock was wrong. The caller is sure that `now` is right. This is one
    transaction for all rooms: if only a part was marked, the rest could become the past while
    nothing runs, and open a ticket. So it has no time limit. It returns the number of readings.
    """
    marked = 0
    limit = now + readings.MAX_FUTURE  # the clock of a sender may be a little ahead
    with connection.transaction():
        connection.execute("SET LOCAL lock_timeout = '200ms'")
        rooms = connection.execute(_LOCK_ROOMS, {"now": now}).fetchall()
        connection.execute(_END_PAUSES, {"until": now})  # it needs the readings before their mark
        for room_id, is_ahead in rooms:
            # If the room was already checked until later than now, it has seen the wrong time.
            parameters = {"room": room_id, "limit": now if is_ahead else limit}
            marked += connection.execute(_MARK_READINGS, parameters).rowcount
        connection.execute(_FORGET_CHECKED, {"now": now})
        _set_back(connection, now)
        connection.execute(_FORGET_REJECTIONS, {"limit": limit})
    return marked


def correct_times(
    connection: psycopg.Connection,
    by: timedelta,
    *,
    since: datetime,
    until: datetime,
    now: datetime,
) -> None:
    """Keep the pauses and the open tickets right when the clock was set `by` this time to `now`.

    Forward, a pause would end too early or at once. So what a person did while the clock was
    behind, from `since` to `until`, moves with it. Back, a pause would become longer than 12 hours
    from now on, an open ticket would begin in the future, and old readings would seem to be new.
    """
    with _short_transaction(connection):
        connection.execute(_END_PAUSES, {"until": until})
        if by > timedelta():
            moved = {"by": by, "since": since, "until": until, "pause": PAUSE}
            connection.execute(_MOVE_RESETS, moved)
            connection.execute(_MOVE_PAUSES, moved)
        else:
            _set_back(connection, now)
            connection.execute(_NOTE_MIXED_READINGS, {"now": now, "future": readings.MAX_FUTURE})


def _set_back(connection: psycopg.Connection, now: datetime) -> None:
    for statement in (_SHORTEN_PAUSES, _SET_RESETS_BACK, _SET_TICKETS_BACK):
        connection.execute(statement, {"now": now, "pause": PAUSE})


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
        if (mixed_until := room["humidity_mixed_until"]) is not None:
            series = [one for one in series if one[0] > mixed_until]
        paused_until = None if ticket else room["humidity_paused_until"]
        if series and paused_until is not None:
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
