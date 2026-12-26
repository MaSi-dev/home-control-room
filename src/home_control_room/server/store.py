"""Write readings to the database and delete old ones."""

import dataclasses
from collections.abc import Sequence
from datetime import datetime, timedelta

import psycopg

from home_control_room.server import humidity_check
from home_control_room.server.humidity import LOOK_BACK
from home_control_room.server.readings import (
    MAX_FUTURE,
    HeatingReading,
    Message,
    Reading,
    Rejection,
)

# For each room, so that a long backlog is deleted in short transactions.
DELETE_BATCH = 1000

_ADD_ROOM = """
    INSERT INTO rooms (name)
    SELECT %(room)s WHERE NOT EXISTS (SELECT FROM rooms WHERE name = %(room)s)
    ON CONFLICT DO NOTHING
"""
# A reading that was marked as wrong gives way to a real one with the same time.
_DELETE_WRONG_READING = """
    DELETE FROM readings USING rooms
    WHERE rooms.id = room_id AND name = %(room)s AND measured_at = %(measured_at)s
        AND clock_was_wrong
"""
_ADD_READING = """
    INSERT INTO readings (room_id, measured_at, temperature, humidity, battery, rssi)
    SELECT id, %(measured_at)s, %(temperature)s, %(humidity)s, %(battery)s, %(rssi)s
    FROM rooms WHERE name = %(room)s
    ON CONFLICT DO NOTHING
"""
_DELETE_WRONG_HEATING = """
    DELETE FROM heating_readings USING rooms
    WHERE rooms.id = room_id AND name = %(room)s AND measured_at = %(measured_at)s
        AND clock_was_wrong
"""
_ADD_HEATING = """
    INSERT INTO heating_readings
        (room_id, measured_at, temperature, target_temperature, valve_position)
    SELECT id, %(measured_at)s, %(temperature)s, %(target_temperature)s, %(valve_position)s
    FROM rooms WHERE name = %(room)s
    ON CONFLICT DO NOTHING
"""
# Messages can arrive late or twice, so the time never goes back.
_NOTE_REJECTION = """
    UPDATE rooms SET last_rejected_at = %(rejected_at)s
    WHERE name = %(room)s AND (last_rejected_at IS NULL OR last_rejected_at < %(rejected_at)s)
"""
# Whether a room has readings to delete that its check still needs.
_IS_BEHIND = """
    EXISTS (SELECT FROM readings WHERE room_id = rooms.id AND NOT clock_was_wrong
        AND measured_at > humidity_checked_until AND measured_at < %(limit)s + %(look_back)s)
"""
# One search per room, because the primary key starts with the room.
_DELETE_OLD = f"""
    DELETE FROM readings USING (
        SELECT old.room_id, old.measured_at
        FROM rooms CROSS JOIN LATERAL (
            SELECT room_id, measured_at FROM readings
            WHERE room_id = rooms.id AND measured_at < %(limit)s
            ORDER BY measured_at LIMIT %(batch)s
        ) AS old
        WHERE NOT {_IS_BEHIND}
    ) AS expired
    WHERE readings.room_id = expired.room_id AND readings.measured_at = expired.measured_at
"""  # noqa: S608

# Nothing else needs these, so they never wait for a check.
_DELETE_OLD_HEATING = """
    DELETE FROM heating_readings USING (
        SELECT old.room_id, old.measured_at
        FROM rooms CROSS JOIN LATERAL (
            SELECT room_id, measured_at FROM heating_readings
            WHERE room_id = rooms.id AND measured_at < %(limit)s
            ORDER BY measured_at LIMIT %(batch)s
        ) AS old
    ) AS expired
    WHERE heating_readings.room_id = expired.room_id
        AND heating_readings.measured_at = expired.measured_at
"""
_MARK_HEATING = """
    UPDATE heating_readings SET clock_was_wrong = true
    WHERE room_id IN (SELECT id FROM rooms) AND measured_at > %(limit)s AND NOT clock_was_wrong
"""


class ReadingStore:
    """All database work of the worker, with one connection in autocommit mode."""

    def __init__(self, connection: psycopg.Connection) -> None:
        self._connection = connection

    def save(self, messages: Sequence[Message]) -> None:
        """Store all messages or none. Readings that are already stored are ignored."""
        rooms = [{"room": message.room} for message in messages]
        readings = [dataclasses.asdict(m) for m in messages if isinstance(m, Reading)]
        rejections = [dataclasses.asdict(m) for m in messages if isinstance(m, Rejection)]
        heating = [dataclasses.asdict(m) for m in messages if isinstance(m, HeatingReading)]
        with self._connection.transaction(), self._connection.cursor() as cursor:
            cursor.executemany(_ADD_ROOM, rooms)
            cursor.executemany(_DELETE_WRONG_READING, readings)
            cursor.executemany(_ADD_READING, readings)
            cursor.executemany(_NOTE_REJECTION, rejections)
            cursor.executemany(_DELETE_WRONG_HEATING, heating)
            cursor.executemany(_ADD_HEATING, heating)

    def delete_older_than(self, limit: datetime, *, batch: int = DELETE_BATCH) -> int:
        """Delete some old readings and return their number. Repeat this until it returns 0.

        A room keeps all readings of its sensor as long as its humidity was not checked.
        """
        parameters = {"limit": limit, "look_back": LOOK_BACK, "batch": batch}
        return sum(
            self._connection.execute(statement, parameters).rowcount
            for statement in (_DELETE_OLD, _DELETE_OLD_HEATING)
        )

    def rooms_behind(self, limit: datetime) -> int:
        """Return how many rooms still need readings that are older than `limit`."""
        query = f"SELECT count(*) FROM rooms WHERE {_IS_BEHIND}"  # noqa: S608
        parameters = {"limit": limit, "look_back": LOOK_BACK}
        return self._connection.execute(query, parameters).fetchone()[0]

    def rooms(self) -> list[int]:
        return humidity_check.room_ids(self._connection)

    def forget_wrong_times(self, now: datetime) -> int:
        """Never use what is from a later time than now. Return the number of such readings."""
        # All or nothing, as explained there.
        with self._connection.transaction():
            marked = humidity_check.forget_wrong_times(self._connection, now)
            limit = {"limit": now + MAX_FUTURE}
            return marked + self._connection.execute(_MARK_HEATING, limit).rowcount

    def correct_resets(
        self, by: timedelta, *, since: datetime, until: datetime, now: datetime
    ) -> None:
        """Keep the pauses after a closing right when the clock was set."""
        humidity_check.correct_resets(self._connection, by, since=since, until=until, now=now)

    def check_humidity(self, room_id: int) -> bool:
        """Open and close tickets of one room. Return whether there are more readings to check."""
        return humidity_check.check_room(self._connection, room_id)

    @property
    def closed(self) -> bool:
        """Whether the connection is lost."""
        return self._connection.closed

    def check(self) -> None:
        """Raise an error if the database does not answer."""
        self._connection.execute("SELECT 1")
