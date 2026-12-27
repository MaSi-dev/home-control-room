import threading

import psycopg
import pytest

from home_control_room.server import login_limit
from home_control_room.server import migrate as migrate_module
from home_control_room.server.errors import Refused
from home_control_room.server.migrate import (
    Migration,
    MigrationError,
    load_migrations,
    migrate,
    missing_migrations,
    retire_old_role,
    set_up_roles,
)

FIRST = Migration(1, "0001_first.sql", "CREATE TABLE first (id integer);")
SECOND = Migration(2, "0002_second.sql", "CREATE TABLE second (id integer);")


@pytest.fixture
def connection(database_url):
    with psycopg.connect(database_url, autocommit=True) as connection:
        yield connection


def tables(connection):
    rows = connection.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'hcr'")
    return {name for (name,) in rows}


def test_our_files_are_complete():
    migrations = load_migrations()
    assert [migration.version for migration in migrations] == list(range(1, len(migrations) + 1))
    # The runner opens the transaction. A file that ends it would break "all or nothing".
    assert not any("COMMIT" in migration.script.upper() for migration in migrations)


def test_files_must_be_numbered_without_gaps(tmp_path):
    (tmp_path / "0001_first.sql").write_text("SELECT 1", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("ignored", encoding="utf-8")
    assert [migration.name for migration in load_migrations(tmp_path)] == ["0001_first.sql"]
    (tmp_path / "0003_third.sql").write_text("SELECT 1", encoding="utf-8")
    with pytest.raises(MigrationError, match=r"expected the migration 0002.*0003_third"):
        load_migrations(tmp_path)


def test_each_file_runs_once(connection):
    assert migrate(connection, [FIRST]) == 1
    assert migrate(connection, [FIRST]) == 0
    assert migrate(connection, [FIRST, SECOND]) == 1
    assert tables(connection) == {"schema_migrations", "first", "second"}


def test_an_update_that_fails_changes_nothing(connection):
    third = Migration(3, "0003_broken.sql", "SELECT broken;")
    migrate(connection, [FIRST])
    with pytest.raises(psycopg.errors.UndefinedColumn):
        migrate(connection, [FIRST, SECOND, third])
    assert tables(connection) == {"schema_migrations", "first"}
    assert migrate(connection, [FIRST, SECOND]) == 1  # the lock is free again


def test_asking_what_is_missing_changes_nothing(connection):
    assert missing_migrations(connection, [FIRST, SECOND]) == [FIRST, SECOND]
    assert tables(connection) == set()
    migrate(connection, [FIRST])
    assert missing_migrations(connection, [FIRST, SECOND]) == [SECOND]


def test_changed_file_is_an_error(connection):
    migrate(connection, [FIRST])
    changed = Migration(1, FIRST.name, FIRST.script + " -- changed")
    with pytest.raises(MigrationError, match=r"0001_first\.sql was changed"):
        migrate(connection, [changed, SECOND])
    assert "second" not in tables(connection)


def test_newer_database_is_an_error(connection):
    migrate(connection, [FIRST, SECOND])
    with pytest.raises(MigrationError, match="the database has tables of version 2"):
        migrate(connection, [FIRST])


def test_two_migrations_at_the_same_time_wait_for_each_other(connection, database_url):
    slow = Migration(1, "0001_slow.sql", "SELECT pg_sleep(0.3); " + FIRST.script)
    results = []

    def run():
        with psycopg.connect(database_url, autocommit=True) as other:
            results.append(migrate(other, [slow]))

    threads = [threading.Thread(target=run) for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert sorted(results) == [0, 0, 1]


PASSWORDS = {"hcr_api": "the first password", "hcr_worker": "it's the second"}


def test_passwords_of_the_roles_are_changed_and_never_sent_as_text(connection):
    set_up_roles(connection, dict.fromkeys(PASSWORDS, "an older password"))
    roles = (
        "SELECT rolpassword, rolcanlogin, rolsuper, rolcreatedb, rolcreaterole FROM pg_authid "
        "WHERE rolname IN ('hcr_api', 'hcr_worker')"
    )
    before = connection.execute(roles).fetchall()
    statements = []

    class Recorder:
        pgconn = connection.pgconn
        transaction = connection.transaction

        def execute(self, statement, *arguments):
            text = statement if isinstance(statement, str) else statement.as_string(connection)
            statements.append(text)
            return connection.execute(statement, *arguments)

    set_up_roles(Recorder(), PASSWORDS)
    after = connection.execute(roles).fetchall()
    assert len({row[0] for row in before + after}) == 4
    for row in after:
        assert row[0].startswith("SCRAM-SHA-256$")
        assert row[1:] == (True, False, False, False)
    assert sum("ALTER ROLE" in statement for statement in statements) == 2
    for password in PASSWORDS.values():
        assert password not in "".join(statements)


def test_nobody_can_log_in_with_the_old_role(connection):
    # Other tests on this server may still use the role, so nothing of this stays.
    with connection.transaction(force_rollback=True):
        set_up_roles(connection, PASSWORDS)
        connection.execute("ALTER ROLE hcr_app LOGIN PASSWORD 'an old one'")
        retire_old_role(connection)
        assert connection.execute(
            "SELECT rolcanlogin, rolpassword FROM pg_authid WHERE rolname = 'hcr_app'"
        ).fetchone() == (False, None)


def test_update_to_two_roles_keeps_the_data_and_takes_all_rights_from_the_old_one(connection):
    set_up_roles(connection, PASSWORDS)
    ours = load_migrations()
    migrate(connection, ours[:4])
    connection.execute("INSERT INTO hcr.rooms (name) VALUES ('bathroom')")
    rights = (
        "SELECT count(*) FROM information_schema.column_privileges WHERE grantee = 'hcr_app' "
        "AND table_schema = 'hcr'"
    )
    assert connection.execute(rights).fetchone()[0] > 0
    assert migrate(connection, ours[:5]) == 1
    assert connection.execute(rights).fetchone() == (0,)
    assert connection.execute("SELECT name FROM hcr.rooms").fetchall() == [("bathroom",)]


def test_all_rooms_from_before_the_heating_had_a_sensor(connection):
    set_up_roles(connection, PASSWORDS)
    ours = load_migrations()
    migrate(connection, ours[:6])
    connection.execute("INSERT INTO hcr.rooms (name) VALUES ('bathroom')")
    migrate(connection, ours[:7])
    connection.execute("INSERT INTO hcr.rooms (name) VALUES ('attic')")
    rooms = connection.execute("SELECT name, had_sensor FROM hcr.rooms ORDER BY id").fetchall()
    assert rooms == [("bathroom", True), ("attic", False)]


def test_update_to_known_devices_keeps_users_sessions_and_failed_logins(connection):
    set_up_roles(connection, PASSWORDS)
    ours = load_migrations()
    migrate(connection, ours[:8])
    connection.execute("SET search_path = hcr")
    connection.execute(
        "INSERT INTO users (username, display_name, role, password_hash, must_change_password) "
        "VALUES ('alex', 'Alex', 'admin', 'a hash', false)"
    )
    connection.execute("INSERT INTO sessions (token_hash, user_id) VALUES (%s, 1)", [bytes(32)])
    login_limit_client = login_limit.Client("alex", "192.0.2.1")
    for _ in range(login_limit.PER_USERNAME_AND_ADDRESS):
        connection.execute(
            "INSERT INTO login_attempts (attempted_at, address, username_hash) "
            "VALUES (now(), '192.0.2.1', sha256('alex'))"
        )
    assert migrate(connection, ours[:9]) == 1
    assert connection.execute("SELECT username FROM users").fetchall() == [("alex",)]
    assert connection.execute("SELECT user_id FROM sessions").fetchall() == [(1,)]
    assert connection.execute("SELECT count(*) FROM known_devices").fetchone() == (0,)
    with pytest.raises(Refused):  # the old attempts still count
        login_limit.check(connection, login_limit_client)


def test_command_migrates_with_the_settings_of_the_container(
    database_url, monkeypatch, tmp_path, caplog, capsys
):
    info = psycopg.conninfo.conninfo_to_dict(database_url)
    for variable, name in {
        "PGHOST": "host",
        "PGPORT": "port",
        "PGUSER": "user",
        "PGDATABASE": "dbname",
    }.items():
        if name in info:
            monkeypatch.setenv(variable, str(info[name]))
    # A server without passwords ignores it.
    (tmp_path / "owner").write_text(str(info.get("password", "unused")), encoding="utf-8")
    for name in ("api", "worker"):
        (tmp_path / name).write_text(f"{name} password", encoding="utf-8")
        monkeypatch.setenv(f"HCR_DB_{name.upper()}_PASSWORD_FILE", str(tmp_path / name))
    # The real one would change the role for all other tests on this server.
    retired = []
    monkeypatch.setattr(migrate_module, "retire_old_role", retired.append)
    monkeypatch.setenv("HCR_DB_PASSWORD_FILE", str(tmp_path / "owner"))
    latest = len(load_migrations())
    assert migrate_module.main(["status"]) == 0
    assert capsys.readouterr().out == f"0 {latest}\n"
    assert migrate_module.main([]) == 0
    assert len(retired) == 1
    assert migrate_module.main(["status"]) == 0
    assert capsys.readouterr().out == f"{latest} 0\n"
    with psycopg.connect(database_url) as connection:
        assert tables(connection) >= {"rooms", "readings"}
    (tmp_path / "worker").unlink()
    assert migrate_module.main([]) == 1
    assert "HCR_DB_WORKER_PASSWORD_FILE" in caplog.text
    # After an error, an older version may have to go on with its role.
    assert len(retired) == 1
