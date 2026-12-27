"""Check that a program can log in to the database, and read and write what it needs.

    python -m home_control_room.server.self_test api

deploy/server.sh runs this in the container of each program, with its own login, before the program
starts with new or restored tables. "The database answers" is not enough, because a missing right
would only be noticed later.

It writes only the columns that the program itself writes, because rights can be for single columns.
It names all columns that the program may read, so that it notices if the right for one is missing.
Most tables number their rows, and a number is used up even if the row is taken back. This would
look as if someone had deleted a ticket or an entry of the log. So these statements change no row:
PostgreSQL checks the rights anyway. Only sessions and readings get a real row, which is taken back.
"""

import logging
import os
import sys
from collections.abc import Sequence

import psycopg

from home_control_room.mqtt import SettingsError
from home_control_room.server.database import connection_options

_READ_ROOMS = (
    "SELECT id, name, created_at, last_rejected_at, humidity_open_above, humidity_close_below,"
    " humidity_minutes, humidity_checked_until, humidity_reset_at, humidity_paused_until,"
    " had_sensor FROM rooms LIMIT 1"
)
_READ_READINGS = (
    "SELECT room_id, measured_at, temperature, humidity, battery, rssi, clock_was_wrong"
    " FROM readings LIMIT 1"
)
_READ_HEATING = (
    "SELECT room_id, measured_at, temperature, target_temperature, valve_position, clock_was_wrong"
    " FROM heating_readings LIMIT 1"
)
_READ_LIGHTS = (
    "SELECT room_id, light, changed_at, confirmed_at, is_reachable, is_on, brightness"
    " FROM light_states LIMIT 1"
)
_READ_TICKETS = (
    "SELECT id, number, room_id, status, priority, assignee_id, opened_at, closed_at, version,"
    " open_above, close_below, minutes, highest_humidity, reopened_at, counts_from,"
    " highest_before FROM tickets LIMIT 1"
)

# A program that needs a new right gets a statement here. A test compares them with the rights.
PROGRAMS = {
    "api": (
        "INSERT INTO users (username, display_name, role, password_hash, must_change_password)"
        " SELECT username, 'Self test', 'resident', '', true FROM users WHERE false",
        "UPDATE users SET display_name = 'Self test', role = 'admin', active = false,"
        " password_hash = '', password_changed_at = now(), must_change_password = false,"
        " last_login_at = now() WHERE false",
        "INSERT INTO sessions (token_hash, user_id)"
        " SELECT sha256('self test'), id FROM users LIMIT 1",
        "UPDATE sessions SET last_used_at = now() WHERE token_hash = sha256('self test')",
        "DELETE FROM sessions WHERE token_hash = sha256('self test')",
        "INSERT INTO login_attempts (attempted_at, address, username_hash, device_hash)"
        " SELECT attempted_at, address, username_hash, device_hash FROM login_attempts WHERE false",
        "DELETE FROM login_attempts WHERE false",
        "INSERT INTO known_devices (token_hash, user_id, last_login_at)"
        " SELECT token_hash, user_id, last_login_at FROM known_devices WHERE false",
        "UPDATE known_devices SET last_login_at = now(), login_number = DEFAULT, forgotten = true"
        " WHERE false",
        "DELETE FROM known_devices WHERE false",
        "UPDATE rooms SET humidity_open_above = 65, humidity_close_below = 60,"
        " humidity_minutes = 30, humidity_reset_at = now(), humidity_paused_until = now()"
        " WHERE false",
        "UPDATE tickets SET status = 'closed', priority = 'low', assignee_id = NULL,"
        " closed_at = now(), reopened_at = now(), version = 2, highest_humidity = 70 WHERE false",
        "INSERT INTO ticket_history (ticket_id, time, actor_id, kind, changes, text)"
        " SELECT id, now(), assignee_id, 'comment', '{}', 'Test' FROM tickets WHERE false",
        "INSERT INTO audit_log (time, actor_id, action, target, details)"
        " SELECT now(), id, 'self.test', username, '{}' FROM users WHERE false",
        _READ_ROOMS,
        _READ_READINGS,
        _READ_HEATING,
        _READ_LIGHTS,
        _READ_TICKETS,
        "SELECT id, username, display_name, role, active, password_hash, password_changed_at,"
        " must_change_password, created_at, last_login_at FROM users LIMIT 1",
        "SELECT token_hash, user_id, created_at, last_used_at FROM sessions LIMIT 1",
        "SELECT id, attempted_at, address, username_hash, device_hash FROM login_attempts LIMIT 1",
        "SELECT token_hash, user_id, last_login_at, login_number, forgotten FROM known_devices"
        " LIMIT 1",
        "SELECT id, ticket_id, time, actor_id, kind, changes, text FROM ticket_history LIMIT 1",
        "SELECT id, time, actor_id, action, target, details FROM audit_log LIMIT 1",
    ),
    "worker": (
        "INSERT INTO rooms (name) SELECT name FROM rooms WHERE false",
        "UPDATE rooms SET last_rejected_at = now(), humidity_checked_until = now(),"
        " humidity_reset_at = now(), humidity_paused_until = now(), had_sensor = true"
        " WHERE false",
        # No real reading is so old, see readings.py.
        "INSERT INTO readings (room_id, measured_at, temperature, humidity, battery, rssi)"
        " SELECT min(id), '2000-01-01 00:00Z', 20, 50, 100, -60 FROM rooms HAVING count(*) > 0",
        "UPDATE readings SET clock_was_wrong = true"
        " WHERE room_id = (SELECT min(id) FROM rooms) AND measured_at = '2000-01-01 00:00Z'",
        "DELETE FROM readings"
        " WHERE room_id = (SELECT min(id) FROM rooms) AND measured_at = '2000-01-01 00:00Z'",
        "INSERT INTO heating_readings"
        " (room_id, measured_at, temperature, target_temperature, valve_position)"
        " SELECT min(id), '2000-01-01 00:00Z', 20, 21, 50 FROM rooms HAVING count(*) > 0",
        "UPDATE heating_readings SET clock_was_wrong = true"
        " WHERE room_id = (SELECT min(id) FROM rooms) AND measured_at = '2000-01-01 00:00Z'",
        "DELETE FROM heating_readings"
        " WHERE room_id = (SELECT min(id) FROM rooms) AND measured_at = '2000-01-01 00:00Z'",
        "INSERT INTO light_states"
        " (room_id, light, changed_at, confirmed_at, is_reachable, is_on, brightness)"
        " SELECT min(id), 'Self test', '2000-01-01 00:00Z', '2000-01-01 00:00Z', true, true, 50"
        " FROM rooms HAVING count(*) > 0",
        "UPDATE light_states SET confirmed_at = '2000-01-01 00:01Z'"
        " WHERE room_id = (SELECT min(id) FROM rooms) AND changed_at = '2000-01-01 00:00Z'",
        "DELETE FROM light_states"
        " WHERE room_id = (SELECT min(id) FROM rooms) AND changed_at = '2000-01-01 00:00Z'",
        "INSERT INTO tickets (room_id, opened_at, counts_from, open_above, close_below, minutes,"
        " highest_humidity) SELECT id, now(), now(), 65, 60, 30, 70 FROM rooms WHERE false",
        "UPDATE tickets SET highest_humidity = 71, status = 'closed', closed_at = now(),"
        " counts_from = now(), highest_before = 71, version = 2 WHERE false",
        "INSERT INTO ticket_history (ticket_id, time, kind, changes)"
        " SELECT id, now(), 'opened', '{}' FROM tickets WHERE false",
        "INSERT INTO audit_log (time, action, target, details)"
        " SELECT now(), 'self.test', number, '{}' FROM tickets WHERE false",
        _READ_ROOMS,
        _READ_READINGS,
        _READ_HEATING,
        _READ_LIGHTS,
        _READ_TICKETS,
    ),
}

logger = logging.getLogger(__name__)


def run(connection: psycopg.Connection, program: str) -> None:
    """Raise an error of the database if something does not work. Nothing stays."""
    with connection.transaction(force_rollback=True):
        for statement in PROGRAMS[program]:
            connection.execute(statement)


def main(arguments: Sequence[str] | None = None) -> int:
    (program,) = sys.argv[1:] if arguments is None else arguments
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        with psycopg.connect(**connection_options(os.environ)) as connection:
            run(connection, program)
    except (SettingsError, psycopg.Error) as error:
        logger.error("the program %s cannot use the database: %s", program, error)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
