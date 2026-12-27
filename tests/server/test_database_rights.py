"""What the programs may do in the database, and the audit log that nobody can change."""

import psycopg
import pytest

from home_control_room.server import audit

# For each role: the rights for whole tables, and those for single columns.
TABLES = {
    "hcr_api": {
        "rooms": {"SELECT"},
        "readings": {"SELECT"},
        "heating_readings": {"SELECT"},
        "light_states": {"SELECT"},
        "users": {"SELECT"},
        "sessions": {"SELECT", "DELETE"},
        "login_attempts": {"SELECT", "DELETE"},
        "known_devices": {"SELECT", "DELETE"},
        "audit_log": {"SELECT"},
        "tickets": {"SELECT"},
        "ticket_history": {"SELECT"},
    },
    "hcr_worker": {
        "rooms": {"SELECT"},
        "readings": {"SELECT", "DELETE"},
        "heating_readings": {"SELECT", "DELETE"},
        "light_states": {"SELECT", "DELETE"},
        "tickets": {"SELECT"},
    },
    "hcr_app": {},  # the only role of the programs in older versions
}
COLUMNS = {
    "hcr_api": {
        ("rooms", "UPDATE"): {
            "humidity_open_above",
            "humidity_close_below",
            "humidity_minutes",
            "humidity_reset_at",
            "humidity_paused_until",
        },
        ("users", "INSERT"): {
            "username",
            "display_name",
            "role",
            "password_hash",
            "must_change_password",
        },
        ("users", "UPDATE"): {
            "display_name",
            "role",
            "active",
            "password_hash",
            "password_changed_at",
            "must_change_password",
            "last_login_at",
        },
        ("sessions", "INSERT"): {"token_hash", "user_id"},
        ("sessions", "UPDATE"): {"last_used_at"},
        ("login_attempts", "INSERT"): {
            "attempted_at",
            "address",
            "username_hash",
            "device_hash",
        },
        ("known_devices", "INSERT"): {"token_hash", "user_id", "last_login_at"},
        ("known_devices", "UPDATE"): {"last_login_at", "login_number", "forgotten"},
        ("audit_log", "INSERT"): {"time", "actor_id", "action", "target", "details"},
        ("ticket_history", "INSERT"): {
            "ticket_id",
            "time",
            "actor_id",
            "kind",
            "changes",
            "text",
        },
        ("tickets", "UPDATE"): {
            "status",
            "priority",
            "assignee_id",
            "closed_at",
            "reopened_at",
            "version",
            "highest_humidity",
        },
    },
    "hcr_worker": {
        ("rooms", "INSERT"): {"name"},
        ("rooms", "UPDATE"): {
            "last_rejected_at",
            "humidity_checked_until",
            "humidity_reset_at",
            "humidity_paused_until",
            "had_sensor",
        },
        ("readings", "INSERT"): {
            "room_id",
            "measured_at",
            "temperature",
            "humidity",
            "battery",
            "rssi",
        },
        ("readings", "UPDATE"): {"clock_was_wrong"},
        ("heating_readings", "INSERT"): {
            "room_id",
            "measured_at",
            "temperature",
            "target_temperature",
            "valve_position",
        },
        ("heating_readings", "UPDATE"): {"clock_was_wrong"},
        ("light_states", "INSERT"): {
            "room_id",
            "light",
            "changed_at",
            "confirmed_at",
            "is_reachable",
            "is_on",
            "brightness",
        },
        ("light_states", "UPDATE"): {"confirmed_at"},
        ("tickets", "INSERT"): {
            "room_id",
            "opened_at",
            "counts_from",
            "open_above",
            "close_below",
            "minutes",
            "highest_humidity",
        },
        ("ticket_history", "INSERT"): {"ticket_id", "time", "kind", "changes"},
        ("audit_log", "INSERT"): {"time", "action", "target", "details"},
        ("tickets", "UPDATE"): {
            "status",
            "closed_at",
            "version",
            "highest_humidity",
            "counts_from",
            "highest_before",
        },
    },
    "hcr_app": {},
}
ROLES = sorted(TABLES)


@pytest.mark.parametrize("role", ROLES)
def test_each_role_has_only_the_rights_that_it_needs(owner, role):
    tables, columns = {}, {}
    for table, right in owner.execute(
        "SELECT table_name, privilege_type FROM information_schema.role_table_grants "
        "WHERE table_schema = 'hcr' AND grantee = %s",
        [role],
    ):
        tables.setdefault(table, set()).add(right)
    for table, right, column in owner.execute(
        "SELECT table_name, privilege_type, column_name "
        "FROM information_schema.role_column_grants "
        "WHERE table_schema = 'hcr' AND grantee = %s",
        [role],
    ):
        if right not in tables.get(table, ()):  # a right for the table is one for all columns
            columns.setdefault((table, right), set()).add(column)
    assert tables == TABLES[role]
    assert columns == COLUMNS[role]
    (can_use_schema,) = owner.execute(
        "SELECT has_schema_privilege(%s, 'hcr', 'USAGE')", [role]
    ).fetchone()
    assert can_use_schema == (role != "hcr_app")


def test_nobody_else_has_rights(owner):
    grantees = owner.execute(
        "SELECT DISTINCT grantee FROM information_schema.column_privileges "
        "WHERE table_schema = 'hcr' AND grantee <> current_user"
    ).fetchall()
    assert {name for (name,) in grantees} == {"hcr_api", "hcr_worker"}


NOBODY_MAY = [
    "CREATE TABLE extra (id integer)",
    "CREATE TABLE public.extra (id integer)",
    "CREATE SCHEMA extra",
    "ALTER TABLE readings ADD COLUMN extra integer",
    "DROP TABLE readings",
    "TRUNCATE readings",
    "UPDATE readings SET temperature = 0",
    "UPDATE heating_readings SET target_temperature = 30",
    "UPDATE light_states SET is_on = true",
    "DELETE FROM rooms",
    "UPDATE rooms SET name = 'other'",
    "UPDATE rooms SET created_at = now()",
    "DELETE FROM users",
    "DELETE FROM tickets",
    "UPDATE tickets SET opened_at = now()",
    "SELECT * FROM schema_migrations",
    "DELETE FROM schema_migrations",
    "CREATE ROLE extra",
    "ALTER ROLE hcr_api SUPERUSER",
    "ALTER ROLE hcr_app LOGIN",
    "SET ROLE hcr_app",
    "SET ROLE hcr_api; SET ROLE hcr_worker",
]


@pytest.mark.parametrize("statement", NOBODY_MAY)
@pytest.mark.parametrize("program", ["app", "worker_db"])
def test_programs_may_not_do_more_than_they_need(request, owner, program, statement):
    connection = request.getfixturevalue(program)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        connection.execute(statement)


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO rooms (name) VALUES ('attic')",
        "UPDATE rooms SET humidity_checked_until = now()",
        "UPDATE rooms SET last_rejected_at = now()",
        "INSERT INTO readings VALUES (1, now(), 20, 50, 90, -60)",
        "UPDATE readings SET clock_was_wrong = true",
        "DELETE FROM readings",
        "INSERT INTO heating_readings VALUES (1, now(), 20, 21, 50)",
        "DELETE FROM heating_readings",
        "INSERT INTO light_states VALUES (1, 'Ceiling', now(), now(), true, true, 50)",
        "UPDATE light_states SET confirmed_at = now()",
        "DELETE FROM light_states",
        "INSERT INTO tickets (room_id, opened_at, counts_from, open_above, close_below, "
        "minutes, highest_humidity) VALUES (1, now(), now(), 65, 60, 30, 70)",
    ],
)
def test_the_api_cannot_do_the_work_of_the_worker(app, statement):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        app.execute(statement)


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT password_hash FROM users",
        "SELECT id, display_name FROM users",
        "SELECT * FROM users",
        "INSERT INTO users (username, display_name, role, password_hash) "
        "VALUES ('kim', 'Kim', 'admin', 'x')",
        "UPDATE users SET role = 'admin'",
        "UPDATE users SET password_hash = 'x'",
        "SELECT * FROM sessions",
        "INSERT INTO sessions (token_hash, user_id) VALUES (sha256('x'), 1)",
        "DELETE FROM sessions",
        "SELECT * FROM login_attempts",
        "DELETE FROM login_attempts",
        "SELECT * FROM known_devices",
        "UPDATE known_devices SET forgotten = false",
        "SELECT * FROM audit_log",
        "SELECT kind FROM ticket_history",
        "UPDATE rooms SET humidity_open_above = 99",
        "UPDATE tickets SET assignee_id = 1",
        "UPDATE tickets SET priority = 'low'",
    ],
)
def test_the_worker_cannot_reach_users_logins_and_comments(worker_db, statement):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        worker_db.execute(statement)


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO rooms (name, humidity_open_above) VALUES ('attic', 95)",
        "INSERT INTO rooms (name, humidity_minutes) VALUES ('attic', 240)",
        "INSERT INTO rooms (name, humidity_checked_until) VALUES ('attic', now())",
        "INSERT INTO tickets (room_id, opened_at, counts_from, open_above, close_below, minutes, "
        "highest_humidity, assignee_id) VALUES (1, now(), now(), 65, 60, 30, 70, 1)",
        "INSERT INTO tickets (room_id, opened_at, counts_from, open_above, close_below, minutes, "
        "highest_humidity, priority) VALUES (1, now(), now(), 65, 60, 30, 70, 'low')",
        "INSERT INTO tickets (room_id, opened_at, counts_from, open_above, close_below, minutes, "
        "highest_humidity, status, closed_at) "
        "VALUES (1, now(), now(), 65, 60, 30, 70, 'closed', now())",
        "INSERT INTO ticket_history (ticket_id, kind, actor_id) VALUES (1, 'changed', 1)",
        "INSERT INTO ticket_history (ticket_id, kind, text) VALUES (1, 'comment', 'x')",
        "INSERT INTO audit_log (action, actor_id) VALUES ('login.succeeded', 1)",
        "INSERT INTO readings VALUES (1, now(), 20, 50, 90, -60, true)",
    ],
)
def test_the_worker_adds_only_what_it_has_seen(worker_db, statement):
    """No limits, no person and no words of a person."""
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        worker_db.execute(statement)


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO users (username, display_name, role, password_hash, last_login_at) "
        "VALUES ('kim', 'Kim', 'admin', 'x', now())",
        "INSERT INTO users (username, display_name, role, password_hash, created_at) "
        "VALUES ('kim', 'Kim', 'admin', 'x', now())",
        "INSERT INTO sessions (token_hash, user_id, created_at) "
        "VALUES (sha256('x'), 1, now() + interval '1 year')",
        "INSERT INTO sessions (token_hash, user_id, last_used_at) "
        "VALUES (sha256('x'), 1, now() + interval '1 year')",
        "INSERT INTO login_attempts (id, attempted_at, address, username_hash) "
        "OVERRIDING SYSTEM VALUE VALUES (1, now(), '192.0.2.1', sha256('x'))",
        "INSERT INTO audit_log (id, action) OVERRIDING SYSTEM VALUE VALUES (1, 'logout')",
        "INSERT INTO ticket_history (id, ticket_id, kind) OVERRIDING SYSTEM VALUE "
        "VALUES (1, 1, 'changed')",
    ],
)
def test_the_api_cannot_choose_what_the_database_decides(app, statement):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        app.execute(statement)


@pytest.mark.parametrize("column", ["id", "username", "created_at"])
def test_programs_cannot_rename_users(app, owner, column):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        app.execute(f"UPDATE users SET {column} = DEFAULT")  # noqa: S608


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit_log SET action = 'x'",
        "UPDATE audit_log SET action = 'x' WHERE false",
        "DELETE FROM audit_log",
        "TRUNCATE audit_log",
        "TRUNCATE users CASCADE",
        "DROP TABLE audit_log",
        "ALTER TABLE audit_log DISABLE TRIGGER append_only",
    ],
)
def test_the_audit_log_is_append_only(app, worker_db, owner, statement):
    with app.transaction():
        audit.record(app, "logout", actor=None)
    for connection in (app, worker_db):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            connection.execute(statement)
    if statement.startswith(("DROP", "ALTER")):
        return  # the owner may change tables, as in a migration
    for role in ("origin", "replica"):  # "replica" turns off normal triggers
        owner.execute(f"SET session_replication_role = {role}")
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="append-only"):
            owner.execute(statement)
    assert app.execute("SELECT action FROM audit_log").fetchall() == [("logout",)]


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE ticket_history SET kind = 'closed'",
        "DELETE FROM ticket_history",
        "TRUNCATE ticket_history",
    ],
)
def test_the_history_of_a_ticket_is_append_only(app, worker_db, owner, statement):
    worker_db.execute("INSERT INTO rooms (name) VALUES ('bathroom')")
    worker_db.execute(
        "INSERT INTO tickets (room_id, opened_at, counts_from, open_above, close_below, "
        "minutes, highest_humidity) VALUES (1, now(), now(), 65, 60, 30, 70)"
    )
    worker_db.execute("INSERT INTO ticket_history (ticket_id, kind) VALUES (1, 'opened')")
    for connection in (app, worker_db):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            connection.execute(statement)
    for role in ("origin", "replica"):  # "replica" turns off normal triggers
        owner.execute(f"SET session_replication_role = {role}")
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="append-only"):
            owner.execute(statement)


def test_an_entry_needs_a_transaction(app):
    with pytest.raises(RuntimeError, match="one transaction"):
        audit.record(app, "logout", actor=None)


def test_an_entry_disappears_with_a_change_that_failed(app):
    with pytest.raises(ZeroDivisionError), app.transaction():
        audit.record(app, "logout", actor=None, details={"a": [None, 1]})
        raise ZeroDivisionError
    assert app.execute("SELECT count(*) FROM audit_log").fetchone() == (0,)
