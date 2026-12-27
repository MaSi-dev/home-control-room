"""Write readings to the database and delete old ones."""

import dataclasses
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta

import psycopg

from home_control_room.server import humidity_check
from home_control_room.server.humidity import LOOK_BACK
from home_control_room.server.readings import (
    HeatingReading,
    LightReading,
    Message,
    Reading,
    Rejection,
    WrongTimes,
    max_future,
)

# For each room, so that a long backlog is deleted in short transactions.
DELETE_BATCH = 1000

# After a longer pause nobody knows what a light did in between. So its next message starts a new
# row, also with the same state. This also keeps the times of a wrong clock in their own rows.
MAX_PAUSE = timedelta(minutes=10)

_ADD_ROOM = """
    INSERT INTO rooms (name)
    SELECT %(room)s WHERE NOT EXISTS (SELECT FROM rooms WHERE name = %(room)s)
    ON CONFLICT DO NOTHING
"""
# Only the first message of a sensor changes the room. Readings never wait for a lock, so if
# somebody else is changing the room, `_NOTE_MISSED_SENSORS` does it later. A message that the
# worker skips because of its time never comes here. Nobody else locks a new room.
_NOTE_SENSOR = """
    UPDATE rooms SET had_sensor = true WHERE id IN (
        SELECT id FROM rooms WHERE name = ANY(%s) AND NOT had_sensor
        FOR NO KEY UPDATE SKIP LOCKED
    )
"""
# Once a minute, because the message that found the room locked can be the last one of its sensor.
# One search per room. With EXISTS, PostgreSQL would read the whole table, half a second on a Mac.
_NOTE_MISSED_SENSORS = """
    UPDATE rooms SET had_sensor = true WHERE id IN (
        SELECT id FROM rooms WHERE NOT had_sensor AND (last_rejected_at IS NOT NULL
            OR (SELECT measured_at FROM readings WHERE room_id = rooms.id
                ORDER BY measured_at DESC LIMIT 1) IS NOT NULL)
        FOR NO KEY UPDATE SKIP LOCKED
    )
"""
# A reading that is marked as wrong, or will be, gives way to another one with the same time. The
# same values are only the same message again, also if it comes when that time is there.
_DELETE_WRONG_READING = f"""
    DELETE FROM readings USING rooms
    WHERE rooms.id = room_id AND name = %(room)s AND measured_at = %(measured_at)s
        AND (clock_was_wrong OR measured_at > {humidity_check.FIRST_WRONG_TIME})
        AND (temperature, humidity, battery, rssi) IS DISTINCT FROM (
            %(temperature)s::numeric(4, 1), %(humidity)s::numeric(4, 1), %(battery)s, %(rssi)s)
"""  # noqa: S608
_ADD_READING = """
    INSERT INTO readings (room_id, measured_at, temperature, humidity, battery, rssi)
    SELECT id, %(measured_at)s, %(temperature)s, %(humidity)s, %(battery)s, %(rssi)s
    FROM rooms WHERE name = %(room)s
    ON CONFLICT DO NOTHING
"""
# The same for the heating, but everything later than `now` is wrong, see `max_future`.
_DELETE_WRONG_HEATING = """
    DELETE FROM heating_readings USING rooms
    WHERE rooms.id = room_id AND name = %(room)s AND measured_at = %(measured_at)s
        AND (clock_was_wrong OR measured_at > %(now)s::timestamptz)
        AND (temperature, target_temperature, valve_position) IS DISTINCT FROM (
            %(temperature)s::numeric(4, 1), %(target_temperature)s::numeric(4, 1),
            %(valve_position)s::smallint)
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
# One search per room, because the primary key starts with the room. As long as nobody has noted the
# sensor of a room, its readings are the only sign of it.
_DELETE_OLD = f"""
    DELETE FROM readings USING (
        SELECT old.room_id, old.measured_at
        FROM rooms CROSS JOIN LATERAL (
            SELECT room_id, measured_at FROM readings
            WHERE room_id = rooms.id AND measured_at < %(limit)s
            ORDER BY measured_at LIMIT %(batch)s
        ) AS old
        WHERE had_sensor AND NOT {_IS_BEHIND}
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
    WHERE room_id IN (SELECT id FROM rooms) AND measured_at > %s AND NOT clock_was_wrong
"""
# The target and the position of the valve can be unknown, and `=` is never true then.
_KEEP_HEATING = """
    UPDATE heating_readings SET clock_was_wrong = false FROM rooms
    WHERE rooms.id = room_id AND name = %(room)s AND measured_at = %(measured_at)s
        AND clock_was_wrong
        AND (temperature, target_temperature, valve_position) IS NOT DISTINCT FROM (
            %(temperature)s::numeric(4, 1), %(target_temperature)s::numeric(4, 1),
            %(valve_position)s::smallint)
"""

_DELETE_WRONG = {Reading: _DELETE_WRONG_READING, HeatingReading: _DELETE_WRONG_HEATING}
_ADD = {Reading: _ADD_READING, HeatingReading: _ADD_HEATING}

# Most messages only confirm the state of before. If a row already covers the time of a message with
# the same state, it was only delivered twice.
# But after the clock was set back, a row can reach into the future. It is from the wrong clock, so
# it must not swallow what a light really reports now. Then a new row starts, as for another state.
_ADD_LIGHT = """
    WITH previous AS (
        SELECT light_states.*, (is_reachable, is_on, brightness) IS NOT DISTINCT FROM
            (%(is_reachable)s::boolean, %(is_on)s::boolean, %(brightness)s::smallint) AS is_same
        FROM light_states JOIN rooms ON rooms.id = room_id
        WHERE name = %(room)s AND light = %(light)s AND changed_at <= %(measured_at)s
        ORDER BY changed_at DESC LIMIT 1
    ), confirmed AS (
        UPDATE light_states SET confirmed_at = %(measured_at)s FROM previous
        WHERE light_states.room_id = previous.room_id AND light_states.light = previous.light
            AND light_states.changed_at = previous.changed_at AND is_same
            AND previous.confirmed_at < %(measured_at)s
            AND previous.confirmed_at >= %(measured_at)s - %(max_pause)s
        RETURNING light_states.room_id
    )
    INSERT INTO light_states
        (room_id, light, changed_at, confirmed_at, is_reachable, is_on, brightness)
    SELECT id, %(light)s, %(measured_at)s, %(measured_at)s, %(is_reachable)s, %(is_on)s,
        %(brightness)s
    FROM rooms WHERE name = %(room)s AND NOT EXISTS (SELECT FROM confirmed)
        AND NOT EXISTS (
            SELECT FROM previous WHERE is_same AND confirmed_at >= %(measured_at)s
                AND (confirmed_at <= %(now)s OR %(measured_at)s > %(now)s)
        )
    ON CONFLICT DO NOTHING
"""
_DELETE_OLD_LIGHTS = """
    DELETE FROM light_states USING (
        SELECT room_id, light, changed_at FROM light_states
        WHERE confirmed_at < %(limit)s LIMIT %(batch)s
    ) AS expired
    WHERE light_states.room_id = expired.room_id AND light_states.light = expired.light
        AND light_states.changed_at = expired.changed_at
"""
# These are not marked as wrong, but deleted: nobody needs them, and they show habits. A row that
# begins before this time and ends after it was continued by the wrong clock.
_DELETE_WRONG_LIGHTS = "DELETE FROM light_states WHERE confirmed_at > %s"


class ReadingStore:
    """All database work of the worker, with one connection in autocommit mode."""

    def __init__(self, connection: psycopg.Connection) -> None:
        self._connection = connection

    def save(
        self,
        messages: Sequence[Message],
        *,
        now: datetime,
        wrong_times: WrongTimes | None = None,
    ) -> None:
        """Store all messages or none. Readings that are already stored are ignored.

        `wrong_times` is there while the wrong readings from before are not marked yet.
        """
        rooms = [{"room": message.room} for message in messages]
        with self._connection.transaction(), self._connection.cursor() as cursor:
            cursor.executemany(_ADD_ROOM, rooms)
            if sensors := {m.room for m in messages if isinstance(m, Reading | Rejection)}:
                cursor.execute(_NOTE_SENSOR, [list(sensors)])
            for message in messages:
                if isinstance(message, Rejection):
                    cursor.execute(_NOTE_REJECTION, dataclasses.asdict(message))
                elif isinstance(message, LightReading):
                    state = dataclasses.asdict(message) | {"max_pause": MAX_PAUSE, "now": now}
                    cursor.execute(_ADD_LIGHT, state)
                    continue
                else:
                    # A reading that cannot be real yet never replaces another one.
                    if message.measured_at <= now + max_future(message):
                        self._delete_wrong_reading(cursor, message, wrong_times)
                    cursor.execute(_ADD[type(message)], dataclasses.asdict(message))
                # Now, because after a lost connection nobody knows whether this was stored.
                if wrong_times and cursor.rowcount:
                    wrong_times.remember(message)

    def _delete_wrong_reading(
        self,
        cursor: psycopg.Cursor,
        real: Reading | HeatingReading,
        wrong_times: WrongTimes | None,
    ) -> None:
        if wrong_times and not wrong_times.knows_another(real):
            times = {"now": wrong_times.now, "limit": wrong_times.limit}
        else:
            times = {"now": None, "limit": None}  # only what is marked already
        cursor.execute(_DELETE_WRONG[type(real)], dataclasses.asdict(real) | times)

    def delete_older_than(self, limit: datetime, *, batch: int = DELETE_BATCH) -> int:
        """Delete some old readings and return their number. Repeat this until it returns 0.

        A room keeps all readings of its sensor as long as its humidity was not checked.
        """
        parameters = {"limit": limit, "look_back": LOOK_BACK, "batch": batch}
        return sum(
            self._connection.execute(statement, parameters).rowcount
            for statement in (_DELETE_OLD, _DELETE_OLD_HEATING, _DELETE_OLD_LIGHTS)
        )

    def rooms_behind(self, limit: datetime) -> int:
        """Return how many rooms still need readings that are older than `limit`."""
        query = f"SELECT count(*) FROM rooms WHERE {_IS_BEHIND}"  # noqa: S608
        parameters = {"limit": limit, "look_back": LOOK_BACK}
        return self._connection.execute(query, parameters).fetchone()[0]

    def rooms(self) -> list[int]:
        """Return all rooms for the next check, and note the sensors that `save` could not note."""
        self._connection.execute(_NOTE_MISSED_SENSORS)
        return humidity_check.room_ids(self._connection)

    def forget_wrong_times(self, wrong_times: WrongTimes) -> int:
        """Never use readings with a wrong time. Return their number."""
        # All or nothing, as explained there.
        with self._connection.transaction(), self._connection.cursor() as cursor:
            marked = humidity_check.forget_wrong_times(self._connection, wrong_times)
            marked += cursor.execute(_MARK_HEATING, [wrong_times.now]).rowcount
            if wrong_times.heating:
                heating = map(dataclasses.asdict, wrong_times.heating.values())
                cursor.executemany(_KEEP_HEATING, heating)
                marked -= cursor.rowcount
            return marked

    def delete_wrong_lights(self, now: datetime) -> int:
        """Delete all states of lights from a later time than now, and return their number.

        `now` is the first moment in which the clock can be trusted. Later, nobody can tell wrong
        states and real ones apart. So this must work before the next message is stored.
        """
        return self._connection.execute(_DELETE_WRONG_LIGHTS, [now]).rowcount

    def correct_times(self, until: datetime, meanwhile: Mapping[str, float]) -> None:
        """Begin the check of all rooms again after the clock was set. Before, it said `until`.
        `meanwhile` has the highest humidity of each room that was stored since then."""
        humidity_check.correct_times(self._connection, until, meanwhile)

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
