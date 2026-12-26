"""Save the database, load it again, and refuse everything that is not a complete backup."""

import gzip
import io
import json
import secrets
import sys
import tarfile
import types

import psycopg
import pytest
from psycopg import sql
from support.databases import PASSWORDS, connect, new_database

from home_control_room.server import audit, backup, demo, self_test
from home_control_room.server.backup import BackupError
from home_control_room.server.migrate import (
    Migration,
    MigrationError,
    load_migrations,
    migrate,
    set_up_roles,
)

OURS = load_migrations()
# Everything that needs care in the text format of COPY.
DIFFICULT_TEXT = "Tür\n\\.\n\\N a\tb\r 'quoted' \\x41 🌡️"


@pytest.fixture
def empty():
    """A connection to an empty database, into which a backup is loaded."""
    with new_database() as url, connect(url) as connection:
        yield connection


@pytest.fixture
def filled(owner, add_user):
    """The database of a home, with something in every table."""
    owner.execute(
        "ALTER TABLE rooms ALTER COLUMN humidity_checked_until SET DEFAULT '2030-01-01 12:00+00'"
    )
    owner.execute(
        "INSERT INTO rooms (name, last_rejected_at) VALUES ('attic', now()), ('hall', NULL)"
    )
    owner.execute("DELETE FROM rooms WHERE name = 'attic'")  # a gap in the numbers
    owner.execute(
        "INSERT INTO readings SELECT 2, '2030-01-01'::timestamptz + n * interval '1 minute', "
        "-0.5 + n % 7, 50.5, 90, -60, n % 5 = 0 FROM generate_series(1, 20000) AS n"
    )
    owner.execute(
        "INSERT INTO heating_readings "
        "SELECT 2, '2030-01-01'::timestamptz + n * interval '1 minute', "
        "-0.5 + n % 7, 21, NULLIF(n % 101, 0), n % 5 = 0 FROM generate_series(1, 300) AS n"
    )
    owner.execute(
        "INSERT INTO light_states "
        "SELECT 2, %s, day, day + interval '1 hour', on_or_not IS NOT NULL, on_or_not, "
        "CASE WHEN on_or_not THEN 60 END "
        "FROM generate_series('2030-01-01'::timestamptz, '2030-02-01', '1 day') AS day, "
        "LATERAL (SELECT (ARRAY[true, false, NULL])[1 + extract(day FROM day)::int %% 3]) "
        "AS state (on_or_not)",
        [DIFFICULT_TEXT],
    )
    alex = add_user("alex", "admin")
    owner.execute(
        "INSERT INTO tickets (room_id, assignee_id, opened_at, counts_from, open_above, "
        "close_below, minutes, highest_humidity) VALUES (2, %s, now(), now(), 65, 60, 30, 70.5)",
        [alex.id],
    )
    owner.execute(
        "INSERT INTO ticket_history (ticket_id, actor_id, kind, text) "
        "VALUES (1, %s, 'comment', %s)",
        [alex.id, DIFFICULT_TEXT],
    )
    with owner.transaction():
        audit.record(owner, "invented", actor=alex.id, details={"text": DIFFICULT_TEXT, "n": None})
    owner.execute(
        "INSERT INTO sessions (token_hash, user_id) VALUES (%s, %s)", [bytes(32), alex.id]
    )
    owner.execute(
        "INSERT INTO login_attempts (attempted_at, address, username_hash) "
        "VALUES (now(), '192.0.2.1', %s)",
        [bytes(32)],
    )
    return owner


def content(connection):
    """All rows of all tables that a backup must contain."""
    names = backup.SAVED
    queries = [sql.SQL("SELECT * FROM {} ORDER BY 1, 2").format(sql.Identifier(n)) for n in names]
    return {n: connection.execute(q).fetchall() for n, q in zip(names, queries, strict=True)}


def saved(connection):
    file = io.BytesIO()
    backup.save(connection, file)
    connection.isolation_level = connection.read_only = None
    return file.getvalue()


def opened(data):
    return io.BufferedReader(io.BytesIO(data))


def members(data):
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        return [(entry, archive.extractfile(entry).read()) for entry in archive]


def packed(entries):
    file = io.BytesIO()
    with tarfile.open(fileobj=file, mode="w:gz") as archive:
        for entry, data in entries:
            entry.size = len(data)
            archive.addfile(entry, io.BytesIO(data))
    return file.getvalue()


def with_manifest(data, change):
    """The same backup after `change(manifest)`."""
    (entry, text), *tables = members(data)
    manifest = json.loads(text)
    change(manifest)
    return packed([(entry, json.dumps(manifest).encode()), *tables])


# --- Complete backups ---


def test_everything_comes_back(filled, empty):
    data = saved(filled)
    manifest = backup.check(opened(data))
    assert f"{manifest}".endswith(f"with 20000 readings and tables of version {len(OURS)}")
    backup.load(empty, opened(data), PASSWORDS)
    assert content(empty) == content(filled)
    assert content(empty)["ticket_history"][0][-1] == DIFFICULT_TEXT
    assert content(empty)["tickets"][0][1] == "INC-000001"
    # The time from which readings count, also for rooms that become known later.
    empty.execute("INSERT INTO rooms (name) VALUES ('cellar')")
    assert empty.execute(
        "SELECT id, humidity_checked_until = '2030-01-01 12:00+00' FROM rooms WHERE name = 'cellar'"
    ).fetchone() == (3, True)


def test_new_rows_get_new_numbers(filled, empty):
    backup.load(empty, opened(saved(filled)), PASSWORDS)
    with empty.transaction():
        audit.record(empty, "invented", actor=None)
    newest = "SELECT max(id) FROM audit_log"
    assert empty.execute(newest).fetchone()[0] == filled.execute(newest).fetchone()[0] + 1


def test_numbers_of_an_empty_table_start_with_one(owner, empty):
    backup.load(empty, opened(saved(owner)), PASSWORDS)
    empty.execute("INSERT INTO rooms (name) VALUES ('hall')")
    assert empty.execute("SELECT id FROM rooms").fetchone() == (1,)


def test_sessions_and_network_addresses_are_not_in_it(filled, empty):
    data = saved(filled)
    names = [entry.name for entry, _ in members(data)]
    assert names == ["manifest.json", *(f"{table}.copy" for table in backup.SAVED)]
    assert b"192.0.2.1" not in b"".join(text for _, text in members(data))
    backup.load(empty, opened(data), PASSWORDS)
    assert empty.execute(
        "SELECT (SELECT count(*) FROM sessions) + (SELECT count(*) FROM login_attempts)"
    ).fetchone() == (0,)


def test_the_log_stays_append_only_after_a_restore(filled, empty):
    backup.load(empty, opened(saved(filled)), PASSWORDS)
    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="append-only"):
        empty.execute("DELETE FROM audit_log")


def test_all_tables_are_from_the_same_moment(filled, database_url):
    """The programs go on working while a backup is written."""
    before = filled.execute("SELECT count(*) FROM readings").fetchone()[0]

    class BusyFile(io.BytesIO):
        def write(self, data):
            busy.execute(
                "INSERT INTO rooms (name) VALUES (gen_random_uuid()::text);"
                "INSERT INTO readings SELECT max(id), now(), 20, 50, 90, -60 FROM rooms;"
                "UPDATE readings SET humidity = 1 WHERE measured_at < '2030-01-01 01:00+00'"
            )
            return super().write(data)

    with connect(database_url) as busy:
        file = BusyFile()
        backup.save(filled, file)
    rows = {table.name: table.rows for table in backup.check(opened(file.getvalue())).tables}
    assert (rows["rooms"], rows["readings"]) == (1, before)


def test_a_full_disk_ends_the_backup_at_once(filled):
    class FullDisk(io.BytesIO):
        def write(self, data):
            if self.tell() > 1000:
                raise OSError("no space left")
            return super().write(data)

    with pytest.raises(OSError, match="no space left"):
        backup.save(filled, FullDisk())
    assert filled.execute("SELECT 1").fetchone() == (1,)


@pytest.mark.parametrize("version", range(backup.OLDEST_VERSION, len(OURS) + 1))
def test_a_backup_of_an_older_version_is_brought_up_to_date(database_url, empty, version):
    with connect(database_url) as connection:
        set_up_roles(connection, PASSWORDS)
        migrate(connection, OURS[:version])
        connection.execute("INSERT INTO rooms (name) VALUES ('hall')")
        connection.execute("INSERT INTO readings VALUES (1, '2030-01-01', 20, 50, 90, -60)")
        data = saved(connection)
    assert len(backup.check(opened(data)).migrations) == version
    backup.load(empty, opened(data), PASSWORDS)
    assert migrate(empty, OURS) == 0
    assert empty.execute("SELECT count(*) FROM readings JOIN rooms ON id = room_id").fetchone() == (
        1,
    )
    # Before version 7 there was no table for the heating. It is empty then, and works.
    names = [table.name for table in backup.check(opened(data)).tables]
    assert ("heating_readings" in names) == (version >= 7)
    assert empty.execute("SELECT count(*) FROM heating_readings").fetchone() == (0,)
    # The same for the lights and version 8.
    assert ("light_states" in names) == (version >= 8)
    assert empty.execute("SELECT count(*) FROM light_states").fetchone() == (0,)
    for program, statements in self_test.PROGRAMS.items():
        empty.execute(f"SET ROLE hcr_{program}")
        with empty.transaction(force_rollback=True):
            for statement in statements:
                empty.execute(statement)
        empty.execute("RESET ROLE")


@pytest.mark.parametrize("lost", ["heating_readings", "light_states"])
def test_a_backup_that_lost_a_newer_table_is_refused(filled, empty, lost):
    """Only an older version may have none."""
    entries = [e for e in members(saved(filled)) if e[0].name != f"{lost}.copy"]

    def without_it(manifest):
        manifest["tables"] = [table for table in manifest["tables"] if table["name"] != lost]

    data = with_manifest(packed(entries), without_it)
    with pytest.raises(BackupError, match="does not have the tables of its version"):
        backup.load(empty, opened(data), PASSWORDS)


# --- What a developer can forget ---


def test_somebody_must_decide_about_each_new_table(owner):
    saved(owner)  # fails with the name of the table if one of our own tables is in neither list
    assert not set(backup.SAVED) & set(backup.LEFT_OUT)
    owner.execute("CREATE TABLE forgotten (id integer)")
    with pytest.raises(BackupError, match=r"forgotten.*SAVED or LEFT_OUT in server/backup\.py"):
        saved(owner)


def test_defaults_that_are_data_are_saved():
    """A default that a migration calculates is different in each database."""

    def defaults():
        with new_database() as url, connect(url) as connection:
            set_up_roles(connection, PASSWORDS)
            migrate(connection, OURS)
            return set(
                connection.execute(
                    "SELECT table_name, column_name, column_default "
                    "FROM information_schema.columns WHERE table_schema = 'hcr'"
                )
            )

    different = {(table, column) for table, column, _ in defaults() ^ defaults()}
    assert different == set(backup.SAVED_DEFAULTS)


# --- Everything else is refused ---


def refused(connection, data, reason):
    """Loading fails. `reason` is a part of the message, which this returns."""
    with pytest.raises((BackupError, MigrationError), match=reason) as error:
        backup.load(connection, opened(data), PASSWORDS)
    return str(error.value)


def test_incomplete_and_damaged_files_are_refused(filled):
    data = saved(filled)
    damaged = bytearray(data)
    damaged[len(data) // 2] ^= 1
    broken = [data[:length] for length in (0, 3, 100, len(data) // 2, len(data) - 1)]
    broken += [bytes(damaged), b"something else", gzip.compress(b"something else")]
    for file in broken:
        with pytest.raises(BackupError, match=r"not a complete backup|changed or is incomplete"):
            backup.check(opened(file))


def test_the_old_format_is_refused_with_help():
    with pytest.raises(BackupError, match=r"old version of the server.*Restore it with that"):
        backup.check(opened(b"PGDMP and more"))


def test_changed_content_is_refused(filled, empty):
    entries = members(saved(filled))
    entries[2] = (entries[2][0], entries[2][1].replace(b"alex", b"axel"))
    reason = "content of users was changed or is incomplete"
    with pytest.raises(BackupError, match=reason):
        backup.check(opened(packed(entries)))
    refused(empty, packed(entries), reason)


def test_other_files_in_the_archive_are_refused(filled):
    entries = members(saved(filled))
    link = tarfile.TarInfo("rooms.copy")
    link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
    for wrong in (
        entries[:-1],
        [*entries, (tarfile.TarInfo("more"), b"")],
        [entries[0], entries[2], entries[1], *entries[3:]],
        [entries[0], (link, b""), *entries[2:]],
        entries[1:],
    ):
        with pytest.raises(BackupError, match="not a complete backup"):
            backup.check(opened(packed(wrong)))


@pytest.mark.parametrize("table", backup.SAVED)
def test_a_missing_table_is_refused(filled, empty, table):
    entries = members(saved(filled))
    manifest = json.loads(entries[0][1])
    manifest["tables"] = [one for one in manifest["tables"] if one["name"] != table]
    entries[0] = (entries[0][0], json.dumps(manifest).encode())
    entries = [(entry, data) for entry, data in entries if entry.name != f"{table}.copy"]
    refused(empty, packed(entries), "does not have the tables of its version")


def test_other_columns_and_names_are_refused(filled, empty):
    data = saved(filled)

    def without_column(manifest):
        manifest["tables"][1]["columns"].remove("role")

    def with_sql(manifest):
        manifest["tables"][1]["columns"][0] = "id) FROM PROGRAM 'invented'; --"

    def without_default(manifest):
        manifest["defaults"] = {}

    refused(empty, with_manifest(data, without_column), "tables of its version")
    empty.execute("DROP SCHEMA hcr CASCADE")
    refused(empty, with_manifest(data, with_sql), "tables of its version")
    empty.execute("DROP SCHEMA hcr CASCADE")
    refused(empty, with_manifest(data, without_default), "settings of its version")


@pytest.mark.parametrize(
    "change",
    [
        lambda manifest: manifest.pop("tables"),
        lambda manifest: manifest.update(tables=[1]),
        lambda manifest: manifest.update(defaults=[]),
        lambda manifest: manifest.update(created_at="yesterday"),
        lambda manifest: manifest.update(created_at="2030-01-01"),
        lambda manifest: manifest["tables"][0].update(rows=None),
        lambda manifest: manifest["tables"][0].update(name=[]),
    ],
)
def test_a_strange_manifest_is_refused(owner, change):
    with pytest.raises(BackupError, match="not a complete backup"):
        backup.check(opened(with_manifest(saved(owner), change)))


def test_the_oldest_version_is_the_first_with_what_nobody_may_lose(database_url):
    with connect(database_url) as connection:
        set_up_roles(connection, PASSWORDS)
        for version in range(1, backup.OLDEST_VERSION + 1):
            migrate(connection, OURS[:version])
            tables = {
                name
                for (name,) in connection.execute(
                    "SELECT tablename FROM pg_tables WHERE schemaname = 'hcr'"
                )
            }
            needed = set(backup.SAVED) - {"heating_readings", "light_states"}
            assert (tables >= needed) == (version == backup.OLDEST_VERSION)


@pytest.mark.parametrize("version", range(backup.OLDEST_VERSION))
def test_a_backup_without_the_newer_tables_is_refused(owner, version):
    """Loading it would work, and replace all tickets, users and the audit log by nothing."""

    def older(manifest):
        manifest["migrations"] = manifest["migrations"][:version]
        manifest["tables"] = manifest["tables"][:version]

    with pytest.raises(BackupError, match="not a complete backup"):
        backup.check(opened(with_manifest(saved(owner), older)))


def test_another_format_is_refused(owner):
    data = with_manifest(saved(owner), lambda manifest: manifest.update(format=2))
    with pytest.raises(BackupError, match="format of another version"):
        backup.check(opened(data))


def test_backups_of_newer_and_of_other_versions_are_refused(filled, empty, monkeypatch):
    newer = Migration(len(OURS) + 1, "9999_newer.sql", "SELECT 1")
    with monkeypatch.context() as patch:
        patch.setattr(backup, "load_migrations", lambda: [*OURS, newer])
        migrate(filled, [*OURS, newer])
        data = saved(filled)
    refused(empty, data, f"the backup has tables of version {len(OURS) + 1}.*newer")
    with pytest.raises(MigrationError, match="the backup has tables of version"):
        backup.check(opened(data))
    with pytest.raises(MigrationError, match="the database has tables of version"):
        saved(filled)  # it is not saved in a way that nobody can read either

    def other_history(manifest):
        manifest["migrations"] = [*manifest["migrations"][:-2], "other"]

    other = with_manifest(data, other_history)
    refused(empty, other, f"{OURS[-1].name} was changed after it ran in the backup")


def test_a_backup_of_the_demo_is_refused(filled, empty):
    with filled.transaction():
        audit.record(filled, demo.MARK, actor=None)
    refused(empty, saved(filled), "backup of the demo")


def test_data_that_breaks_a_rule_is_refused_and_not_shown(filled, empty):
    filled.execute("ALTER TABLE rooms DROP CONSTRAINT rooms_name_check")
    filled.execute("UPDATE rooms SET name = repeat('private', 20)")
    text = refused(empty, saved(filled), r"the data of rooms is not valid \(CheckVio")
    assert "private" not in text


# --- The commands that deploy/server.sh runs ---


def test_commands(filled, database_url, monkeypatch, tmp_path):
    name = f"hcr_test_{secrets.token_hex(6)}"
    monkeypatch.setattr(backup, "RESTORE_DATABASE", name)
    info = psycopg.conninfo.conninfo_to_dict(database_url)
    names = {"host": "PGHOST", "port": "PGPORT", "user": "PGUSER", "dbname": "PGDATABASE"}
    for key, variable in names.items():
        if key in info:
            monkeypatch.setenv(variable, str(info[key]))
    # The passwords do not matter: this server for tests accepts all of them, or only the first one.
    (tmp_path / "secret").write_text(info.get("password", "invented"), encoding="utf-8")
    for secret in ("HCR_DB", "HCR_DB_API", "HCR_DB_WORKER"):
        monkeypatch.setenv(f"{secret}_PASSWORD_FILE", str(tmp_path / "secret"))

    def run(command, data=b""):
        output = types.SimpleNamespace(buffer=io.BytesIO(), write=lambda text: texts.append(text))
        texts = []
        monkeypatch.setattr(sys, "stdin", types.SimpleNamespace(buffer=opened(data)))
        monkeypatch.setattr(sys, "stdout", output)
        return backup.main([command]), output.buffer.getvalue(), "".join(texts)

    status, data, _ = run("save")
    assert status == 0
    status, _, text = run("check", data)
    size = sum(len(content) for _, content in members(data)[1:])
    assert (status, text.split()[0], text.split()[1]) == (0, str(size), "from")
    assert run("check", data[:-1])[0] == 1
    loaded = psycopg.conninfo.make_conninfo(database_url, dbname=name)
    try:
        assert run("load", data[:-1])[0] == 1
        assert run("load", data)[0] == 0  # also after a restore that was interrupted
        with connect(loaded) as connection:
            assert content(connection) == content(filled)
    finally:
        filled.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
