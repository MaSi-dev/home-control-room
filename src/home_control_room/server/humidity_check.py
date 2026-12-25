"""Compare the readings with the limits of each room, and open and close tickets.

Each room remembers until which reading it was checked. So after an interruption, the check goes
through everything that arrived in the meantime, and the result is the same as without it.
"""

import logging
from datetime import UTC, datetime, timedelta

import psycopg
from psycopg.rows import dict_row

from home_control_room.server import tickets
from home_control_room.server.humidity import MAX_GAP, Limits, evaluate

# New readings of one room in one transaction: a week, with one reading per minute.
BATCH = 10_000
# How exactly the time of the last check is stored, which saves writes to the SD card. Checking the
# same readings twice changes nothing, because each change of a ticket stores the exact time.
CHECKED_STEP = timedelta(minutes=5)
BEGINNING = datetime.min.replace(tzinfo=UTC)

# The worker also stores the readings, and must never wait long for something else.
_TIMEOUTS = "SET LOCAL lock_timeout = '1s'; SET LOCAL statement_timeout = '10s'"

# The lock stops a second worker, but not the storing of new readings.
_ROOM = """
    SELECT humidity_open_above, humidity_close_below, humidity_minutes, humidity_checked_until
    FROM rooms WHERE id = %s FOR NO KEY UPDATE
"""
_NEW_READINGS = """
    SELECT measured_at, humidity FROM readings
    WHERE room_id = %s AND measured_at > %s AND measured_at <= %s ORDER BY measured_at LIMIT %s
"""
_READINGS_BEFORE = """
    SELECT measured_at, humidity FROM readings
    WHERE room_id = %s AND measured_at > %s AND measured_at <= %s ORDER BY measured_at
"""

logger = logging.getLogger(__name__)


def check_rooms(connection: psycopg.Connection) -> bool:
    """Check every room. Return whether there are more readings, so that it should run again."""
    more = False
    for (room_id,) in connection.execute("SELECT id FROM rooms ORDER BY id").fetchall():
        try:
            more |= check_room(connection, room_id)
        except Exception as error:
            if connection.closed:
                raise
            # The other rooms still get their check. The full text could contain a reading.
            logger.error("cannot check the humidity of room %d: %s", room_id, type(error).__name__)
    return more


def check_room(connection: psycopg.Connection, room_id: int, *, batch: int = BATCH) -> bool:
    """Check the new readings of one room. Return whether there may be more."""
    with connection.transaction(), connection.cursor(row_factory=dict_row) as cursor:
        cursor.execute(_TIMEOUTS)
        room = cursor.execute(_ROOM, [room_id]).fetchone()
        limits = Limits(
            room["humidity_open_above"], room["humidity_close_below"], room["humidity_minutes"]
        )
        checked_until = room["humidity_checked_until"]
        ticket = tickets.lock_open(connection, room_id)
        # Only now: a person can have closed the ticket while this waited for the locks.
        now = cursor.execute("SELECT clock_timestamp() AS now").fetchone()["now"]
        if checked_until is not None and checked_until > now:
            # The clock was wrong. Without this, nothing would be checked until that time.
            _set_checked_until(connection, room_id, now)
            return False

        # Readings can be a few minutes in the future. They wait until it is their time.
        start = checked_until or BEGINNING
        new = connection.execute(_NEW_READINGS, [room_id, start, now, batch]).fetchall()
        if not new:
            return False
        before = []
        if checked_until is not None:
            first = checked_until - limits.duration - MAX_GAP
            before = connection.execute(_READINGS_BEFORE, [room_id, first, start]).fetchall()
        readings = before + new
        episodes = evaluate(
            readings,
            limits,
            is_open=ticket is not None,
            checked_until=checked_until,
            only_after=tickets.last_closed_by_person(
                connection, room_id, after=readings[0][0], until=now
            ),
        )
        changed = False
        for episode in episodes:
            if episode.opened_at is not None:
                ticket = tickets.open_for_room(
                    connection, room_id, limits, episode.opened_at, episode.highest
                )
                changed = True
            elif float(episode.highest) > ticket["highest_humidity"]:
                tickets.set_highest(connection, ticket["id"], episode.highest)
            if episode.closed_at is not None:
                tickets.close(connection, ticket, episode.closed_at)
                changed = True

        last = new[-1][0]
        more = len(new) == batch
        if changed or more or checked_until is None or last - checked_until >= CHECKED_STEP:
            _set_checked_until(connection, room_id, last)
        return more


def _set_checked_until(connection: psycopg.Connection, room_id: int, time: datetime) -> None:
    connection.execute(
        "UPDATE rooms SET humidity_checked_until = %s WHERE id = %s", [time, room_id]
    )
