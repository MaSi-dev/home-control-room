"""What the programs may do in the database, and the audit log that nobody can change."""

import psycopg
import pytest

from home_control_room.server import audit

RIGHTS = {
    "rooms": {"SELECT", "INSERT"},
    "readings": {"SELECT", "INSERT", "DELETE"},
    "users": {"SELECT", "INSERT"},  # and UPDATE for some columns
    "sessions": {"SELECT", "INSERT", "DELETE"},  # and UPDATE for one column
    "login_attempts": {"SELECT", "INSERT", "DELETE"},
    "audit_log": {"SELECT", "INSERT"},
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


def test_an_entry_needs_a_transaction(app):
    with pytest.raises(RuntimeError, match="one transaction"):
        audit.record(app, "logout", actor=None)


def test_an_entry_disappears_with_a_change_that_failed(app):
    with pytest.raises(ZeroDivisionError), app.transaction():
        audit.record(app, "logout", actor=None, details={"a": [None, 1]})
        raise ZeroDivisionError
    assert app.execute("SELECT count(*) FROM audit_log").fetchone() == (0,)
