"""Write readings to the database and delete old ones."""

import dataclasses
from collections.abc import Sequence
from datetime import datetime

import psycopg

from home_control_room.server import humidity_check
from home_control_room.server.readings import Reading, Rejection

# For each room, so that a long backlog is deleted in short transactions.
DELETE_BATCH = 1000

_ADD_ROOM = """
    INSERT INTO rooms (name)
    SELECT %(room)s WHERE NOT EXISTS (SELECT FROM rooms WHERE name = %(room)s)
    ON CONFLICT DO NOTHING
"""
_ADD_READING = """
    INSERT INTO readings (room_id, measured_at, temperature, humidity, battery, rssi)
    SELECT id, %(measured_at)s, %(temperature)s, %(humidity)s, %(battery)s, %(rssi)s
    FROM rooms WHERE name = %(room)s
    ON CONFLICT DO NOTHING
"""
# Messages can arrive late or twice, so the time never goes back.
_NOTE_REJECTION = """
    UPDATE rooms SET last_rejected_at = %(rejected_at)s
    WHERE name = %(room)s
        AND (last_rejected_at IS NULL OR last_rejected_at < %(rejected_at)s)
"""
# One search per room, because the primary key starts with the room.
_DELETE_OLD = """
    DELETE FROM readings USING (
        SELECT old.room_id, old.measured_at
        FROM rooms CROSS JOIN LATERAL (
            SELECT room_id, measured_at FROM readings
            WHERE room_id = rooms.id AND measured_at < %(limit)s
            ORDER BY measured_at LIMIT %(batch)s
        ) AS old
    ) AS expired
    WHERE readings.room_id = expired.room_id AND readings.measured_at = expired.measured_at
"""


class ReadingStore:
    """All database work of the worker, with one connection in autocommit mode."""

    def __init__(self, connection: psycopg.Connection) -> None:
        self._connection = connection

    def save(self, messages: Sequence[Reading | Rejection]) -> None:
        """Store all messages or none. Readings that are already stored are ignored."""
        rooms = [{"room": message.room} for message in messages]
        readings = [dataclasses.asdict(m) for m in messages if isinstance(m, Reading)]
        rejections = [dataclasses.asdict(m) for m in messages if isinstance(m, Rejection)]
        with self._connection.transaction(), self._connection.cursor() as cursor:
            cursor.executemany(_ADD_ROOM, rooms)
            cursor.executemany(_ADD_READING, readings)
            cursor.executemany(_NOTE_REJECTION, rejections)

    def delete_older_than(self, limit: datetime, *, batch: int = DELETE_BATCH) -> int:
        """Delete some old readings and return their number. Repeat this until it returns 0."""
        return self._connection.execute(_DELETE_OLD, {"limit": limit, "batch": batch}).rowcount

    def check_humidity(self) -> bool:
        """Open and close tickets. Return whether there are more readings to check."""
        return humidity_check.check_rooms(self._connection)

    def check(self) -> None:
        """Raise an error if the database does not answer."""
        self._connection.execute("SELECT 1")
