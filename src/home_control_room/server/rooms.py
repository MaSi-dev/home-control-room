"""Read rooms, their latest values and the history for the charts."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import psycopg
from psycopg.rows import dict_row


@dataclass(frozen=True, slots=True)
class Range:
    duration: timedelta
    step: timedelta


RANGES = {
    "24h": Range(timedelta(days=1), timedelta(minutes=5)),
    "7d": Range(timedelta(days=7), timedelta(minutes=30)),
    "30d": Range(timedelta(days=30), timedelta(hours=2)),
}

# A room without a sensor is gone if its other devices have reported nothing for 7 days, for example
# after it got another name or was left out in the pairing. Until then it is shown as silent, so
# that somebody notices a broken device. If a device reports again, the room is back.
# Whoever adds another kind of device puts the time of its last value into `greatest`.
# The readings and values are deleted by age. So a room had a sensor if its humidity was checked
# since it exists, and without any value, its own age counts. Only a sensor can cause a ticket.
_IS_GONE = """
    measured_at IS NULL AND last_rejected_at IS NULL AND humidity_checked_until <= created_at
    AND ticket_id IS NULL
    AND coalesce(greatest(heating_at, lights_at), created_at)
        < statement_timestamp() - interval '7 days'
"""

# Readings with `clock_was_wrong` are never shown. This is only noted after the clock was right for
# an hour. Until then, readings from more than 5 minutes in the future would hide everything new.
# One search per room, because the primary key of the readings starts with the room.
# The averages of each hour are for the risk of mould. The app asks every 30 seconds, and this way
# 24 numbers leave the database and not 1440. This day ends now: a reading from the next minutes may
# be shown, but it cannot say anything about the last 24 hours. The heating and the lights have no
# such minutes, because their collectors use the clock of this computer.
# A light can have thousands of rows. So `known_lights` jumps from one light to the next in the
# primary key, with one search each. One that was missing for a day while others reported was
# removed or has a new name. A row that is confirmed in the future is from a wrong clock.
# After a correction of the clock, the rows of a light can overlap. So the latest state is the one
# that was confirmed last, and of two, the one that began later.
_ROOMS = f"""
    WITH RECURSIVE known_lights AS (
        (SELECT room_id, light FROM light_states ORDER BY room_id, light LIMIT 1)
        UNION ALL
        SELECT following.* FROM known_lights CROSS JOIN LATERAL (
            SELECT room_id, light FROM light_states
            WHERE (room_id, light) > (known_lights.room_id, known_lights.light)
            ORDER BY room_id, light LIMIT 1
        ) AS following
    ), latest_lights AS (
        SELECT latest_state.* FROM known_lights CROSS JOIN LATERAL (
            SELECT * FROM light_states
            WHERE room_id = known_lights.room_id AND light = known_lights.light
                AND confirmed_at <= statement_timestamp()
            ORDER BY confirmed_at DESC, changed_at DESC LIMIT 1
        ) AS latest_state
    )
    SELECT id, name, measured_at, temperature::float8, humidity::float8, battery, rssi,
        CASE WHEN last_rejected_at <= statement_timestamp() + interval '5 minutes'
            THEN last_rejected_at END AS last_rejected_at, statement_timestamp() AS server_time,
        humidity_open_above::float8 AS open_above, humidity_close_below::float8 AS close_below,
        humidity_minutes AS minutes, ticket_id, ticket_number, hourly_temperature, hourly_humidity,
        newest_of_day, heating_at, heating_temperature, target_temperature, valve_position, lights,
        {_IS_GONE} AS is_gone
    FROM rooms LEFT JOIN LATERAL (
        SELECT * FROM readings
        WHERE room_id = rooms.id AND NOT clock_was_wrong
            AND measured_at <= statement_timestamp() + interval '5 minutes'
        ORDER BY measured_at DESC LIMIT 1
    ) AS latest ON true
    CROSS JOIN LATERAL (
        SELECT array_agg(temperature) AS hourly_temperature, array_agg(humidity) AS hourly_humidity,
            max(newest) AS newest_of_day
        FROM (
            SELECT avg(readings.temperature)::float8 AS temperature,
                avg(readings.humidity)::float8 AS humidity, max(measured_at) AS newest
            FROM readings
            WHERE room_id = rooms.id AND NOT clock_was_wrong
                AND measured_at >= statement_timestamp() - interval '1 day'
                AND measured_at < statement_timestamp()
            GROUP BY date_bin('1 hour', measured_at, statement_timestamp())
        ) AS hours
    ) AS last_day
    LEFT JOIN (
        SELECT room_id AS ticket_room, id AS ticket_id, number AS ticket_number
        FROM tickets WHERE status <> 'closed'
    ) AS open_ticket ON ticket_room = rooms.id
    LEFT JOIN LATERAL (
        SELECT measured_at AS heating_at, temperature::float8 AS heating_temperature,
            target_temperature::float8 AS target_temperature, valve_position
        FROM heating_readings
        WHERE room_id = rooms.id AND NOT clock_was_wrong
            AND measured_at <= statement_timestamp()
        ORDER BY measured_at DESC LIMIT 1
    ) AS latest_heating ON true
    CROSS JOIN LATERAL (
        SELECT coalesce(json_agg(json_build_object('name', light, 'measured_at', confirmed_at,
            'reachable', is_reachable, 'on', is_on, 'brightness', brightness) ORDER BY light)
            FILTER (WHERE confirmed_at >
                (SELECT max(confirmed_at) FROM latest_lights) - interval '1 day'), '[]') AS lights,
            max(confirmed_at) AS lights_at
        FROM latest_lights
        WHERE room_id = rooms.id
    ) AS lights_of_room
    ORDER BY name
"""  # noqa: S608

_HISTORY = """
    SELECT date_bin(%(step)s, measured_at, 'epoch') AS time,
        round(avg(temperature), 1)::float8 AS temperature,
        min(temperature)::float8 AS temperature_min,
        max(temperature)::float8 AS temperature_max,
        round(avg(humidity), 1)::float8 AS humidity,
        min(humidity)::float8 AS humidity_min,
        max(humidity)::float8 AS humidity_max
    FROM readings
    WHERE room_id = %(room)s AND measured_at >= %(start)s AND measured_at < %(end)s
        AND NOT clock_was_wrong
    GROUP BY 1 ORDER BY 1
"""


def latest(connection: psycopg.Connection) -> Iterator[dict]:
    """Return all rooms that are not gone. Without any reading, the values of a room are None."""
    return (row for row in _all(connection) if not row["is_gone"])


def get(connection: psycopg.Connection, room_id: int) -> dict:
    """Return a room, also one that is gone."""
    return next(row for row in _all(connection) if row["id"] == room_id)


def _all(connection: psycopg.Connection) -> Iterator[dict]:
    with connection.cursor(row_factory=dict_row) as cursor:
        yield from cursor.execute(_ROOMS)


def exists(connection: psycopg.Connection, room_id: int) -> bool:
    return connection.execute("SELECT FROM rooms WHERE id = %s", [room_id]).fetchone() is not None


def database_time(connection: psycopg.Connection) -> datetime:
    return connection.execute("SELECT statement_timestamp()").fetchone()[0].astimezone(UTC)


def period(chosen: Range, now: datetime) -> tuple[datetime, datetime]:
    """Return the start and end of full steps. The last one is the step that is running now."""
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    end = epoch + ((now - epoch) // chosen.step + 1) * chosen.step
    return end - chosen.duration, end


def history(
    connection: psycopg.Connection, room_id: int, step: timedelta, start: datetime, end: datetime
) -> list[dict]:
    """Return the averages of all steps that have readings."""
    parameters = {"room": room_id, "step": step, "start": start, "end": end}
    with connection.cursor(row_factory=dict_row) as cursor:
        return cursor.execute(_HISTORY, parameters).fetchall()
