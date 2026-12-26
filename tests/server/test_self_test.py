import psycopg
import pytest

from home_control_room.server import self_test

CONTENT = """
    SELECT (SELECT count(*) FROM rooms), (SELECT count(*) FROM readings),
        (SELECT count(*) FROM users), (SELECT count(*) FROM sessions),
        (SELECT count(*) FROM audit_log), (SELECT count(*) FROM tickets),
        (SELECT count(*) FROM heating_readings), (SELECT count(*) FROM light_states)
"""
NUMBERS = "SELECT sequencename, last_value FROM pg_sequences WHERE schemaname = 'hcr' ORDER BY 1"


@pytest.fixture
def programs(app, worker_db):
    """The connection of each program, with its own role."""
    connections = {"api": app, "worker": worker_db}
    assert connections.keys() == self_test.PROGRAMS.keys()
    return connections


@pytest.mark.parametrize("filled", [False, True])
def test_it_leaves_nothing_behind(programs, owner, filled):
    if filled:
        owner.execute("INSERT INTO rooms (name) VALUES ('invented')")
        owner.execute(
            "INSERT INTO users (username, display_name, role, password_hash, must_change_password)"
            " VALUES ('invented', 'Invented', 'resident', '', true)"
        )
    content = owner.execute(CONTENT).fetchone()
    # A missing number would look as if someone had deleted a ticket or an entry of the log.
    numbers = owner.execute(NUMBERS).fetchall()
    for program, connection in programs.items():
        self_test.run(connection, program)
    assert owner.execute(CONTENT).fetchone() == content
    assert owner.execute(NUMBERS).fetchall() == numbers


def works(connection, program):
    try:
        self_test.run(connection, program)
    except psycopg.errors.InsufficientPrivilege:
        return False
    return True


@pytest.mark.parametrize("program", self_test.PROGRAMS)
def test_it_notices_each_missing_right(programs, owner, program):
    connection = programs[program]
    role = connection.info.user
    tables = owner.execute(
        "SELECT table_name, privilege_type FROM information_schema.role_table_grants "
        "WHERE grantee = %s AND table_schema = 'hcr'",
        [role],
    ).fetchall()
    columns = owner.execute(
        "SELECT table_name, privilege_type || ' (' || column_name || ')', "
        "(table_name, privilege_type) FROM information_schema.role_column_grants "
        "WHERE grantee = %s AND table_schema = 'hcr'",
        [role],
    ).fetchall()
    rights = tables + [(table, right) for table, right, whole in columns if whole not in tables]
    assert len(rights) > 10
    unnoticed = []
    for table, right in rights:
        owner.execute(f"REVOKE {right} ON {table} FROM {role}")
        if works(connection, program):
            unnoticed.append((table, right))
        owner.execute(f"GRANT {right} ON {table} TO {role}")
    assert unnoticed == []
    assert works(connection, program)


@pytest.mark.parametrize("program", self_test.PROGRAMS)
def test_it_reads_each_column_that_the_program_may_read(programs, owner, program):
    """So it does not matter which of them a query of the program uses."""
    connection = programs[program]
    role = connection.info.user
    readable = owner.execute(
        "SELECT table_name, array_agg(column_name::text) FROM information_schema.columns "
        "JOIN information_schema.role_table_grants USING (table_schema, table_name) "
        "WHERE grantee = %s AND table_schema = 'hcr' AND privilege_type = 'SELECT' "
        "GROUP BY table_name",
        [role],
    ).fetchall()
    assert len(readable) >= 3
    unnoticed = []
    for table, columns in readable:
        owner.execute(f"REVOKE SELECT ON {table} FROM {role}")  # noqa: S608
        for missing in columns:
            others = ", ".join(column for column in columns if column != missing)
            owner.execute(f"GRANT SELECT ({others}) ON {table} TO {role}")
            if works(connection, program):
                unnoticed.append((table, missing))
            owner.execute(f"REVOKE SELECT ({others}) ON {table} FROM {role}")  # noqa: S608
        owner.execute(f"GRANT SELECT ON {table} TO {role}")
    assert unnoticed == []
    assert works(connection, program)


def test_command_says_which_program_has_a_problem(monkeypatch, tmp_path, caplog):
    (tmp_path / "secret").write_text("invented", encoding="utf-8")
    monkeypatch.setenv("HCR_DB_PASSWORD_FILE", str(tmp_path / "secret"))
    monkeypatch.setenv("PGHOST", str(tmp_path))
    assert self_test.main(["api"]) == 1
    assert "the program api cannot use the database" in caplog.text
