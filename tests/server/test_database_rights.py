"""What the programs may do in the database, and the audit log that nobody can change."""

import psycopg
import pytest

from home_control_room.server import audit

RIGHTS = {
    "rooms": {"SELECT", "INSERT"},  # and UPDATE for some columns
    "readings": {"SELECT", "INSERT", "DELETE"},  # and UPDATE for one column
    "users": {"SELECT", "INSERT"},  # and UPDATE for some columns
    "sessions": {"SELECT", "INSERT", "DELETE"},  # and UPDATE for one column
    "login_attempts": {"SELECT", "INSERT", "DELETE"},
    "known_devices": {"SELECT", "INSERT", "DELETE"},  # and UPDATE for some columns
    "audit_log": {"SELECT", "INSERT"},
    "tickets": {"SELECT", "INSERT"},  # and UPDATE for some columns
    "ticket_history": {"SELECT", "INSERT"},
    "schema_migrations": set(),
}


def test_every_table_has_only_the_rights_that_it_needs(app, owner):
    rows = owner.execute(
        "SELECT tablename, array_agg(privilege_type::text) FILTER (WHERE grantee = 'hcr_app') "
        "FROM pg_tables LEFT JOIN information_schema.role_table_grants "
        "ON table_name = tablename AND table_schema = schemaname "
        "WHERE schemaname = 'hcr' GROUP BY tablename"
    )
    assert {table: set(rights or []) for table, rights in rows} == RIGHTS


UPDATES = {
    "rooms": {
        "last_rejected_at",
        "humidity_open_above",
        "humidity_close_below",
        "humidity_minutes",
        "humidity_checked_until",
    },
    "readings": {"clock_was_wrong"},
    "tickets": {
        "status",
        "priority",
        "assignee_id",
        "closed_at",
        "version",
        "highest_humidity",
    },
    "users": {
        "display_name",
        "role",
        "active",
        "password_hash",
        "password_changed_at",
        "must_change_password",
        "last_login_at",
    },
    "sessions": {"last_used_at"},
    "known_devices": {"last_login_at", "login_number", "forgotten"},
}


def test_programs_can_change_only_some_columns(app, owner):
    rows = owner.execute(
        "SELECT table_name, array_agg(column_name::text) "
        "FROM information_schema.role_column_grants WHERE grantee = 'hcr_app' "
        "AND table_schema = 'hcr' AND privilege_type = 'UPDATE' GROUP BY table_name"
    )
    assert {table: set(columns) for table, columns in rows} == UPDATES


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
def test_the_audit_log_is_append_only(app, owner, statement):
    with app.transaction():
        audit.record(app, "logout", actor=None)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        app.execute(statement)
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
def test_the_history_of_a_ticket_is_append_only(app, owner, statement):
    app.execute("INSERT INTO rooms (name) VALUES ('bathroom')")
    app.execute(
        "INSERT INTO tickets (room_id, opened_at, open_above, close_below, minutes, "
        "highest_humidity) VALUES (1, now(), 65, 60, 30, 70)"
    )
    app.execute("INSERT INTO ticket_history (ticket_id, kind) VALUES (1, 'opened')")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        app.execute(statement)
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
