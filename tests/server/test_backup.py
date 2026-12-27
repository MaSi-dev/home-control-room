"""Save the database, load it again, and refuse everything that is not a complete backup."""

import gzip
import io
import json
import secrets
import sys
import tarfile
import tracemalloc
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
    with tarfile.open(fileobj=file, mode="w:gz", compresslevel=1) as archive:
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
    # And only sensors could create a room.
    rooms = "SELECT had_sensor FROM rooms WHERE name = 'hall'"
    assert empty.execute(rooms).fetchone() == (version < 7,)
    empty.execute("INSERT INTO rooms (name) VALUES ('attic')")
    rooms = "SELECT had_sensor FROM rooms WHERE name = 'attic'"
    assert empty.execute(rooms).fetchone() == (False,)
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
    assert not backup.SAVED.keys() & backup.LEFT_OUT.keys()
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
    assert {f"{table}.{column}" for table, column in different} == backup.SAVED_DEFAULTS.keys()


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
    data = packed([(entry, text) for entry, text in entries if entry.name != f"{table}.copy"])
    reason = "does not have the tables of its version"
    with pytest.raises(BackupError, match=reason):
        backup.check(opened(data))
    refused(empty, data, reason)


@pytest.mark.parametrize("table", [*backup.SAVED, *backup.LEFT_OUT])
def test_a_damaged_database_is_not_saved(filled, table):
    """Otherwise it would look like a backup, and nobody could restore it."""
    filled.execute(sql.SQL("DROP TABLE {} CASCADE").format(sql.Identifier(table)))
    with pytest.raises((BackupError, psycopg.errors.UndefinedTable), match=table):
        saved(filled)


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("ALTER TABLE readings DROP COLUMN rssi", "columns of its version in readings"),
        ("ALTER TABLE rooms ADD COLUMN note text", "columns of its version in rooms"),
        ("ALTER TABLE users RENAME COLUMN role TO kind", "columns of its version in users"),
        # With these, a restore would round values, or fail.
        ("ALTER TABLE readings ALTER temperature TYPE numeric(5, 2)", "its version in readings"),
        ("ALTER TABLE readings ALTER rssi TYPE integer", "columns of its version in readings"),
        ("CREATE TABLE without_columns ()", "whether a backup contains without_columns"),
    ],
)
def test_a_database_that_somebody_has_changed_is_not_saved(filled, change, reason):
    """The backup would be complete, but no version of the server could restore it."""
    filled.execute(change)
    with pytest.raises(BackupError, match=reason):
        saved(filled)


def test_a_database_without_a_saved_default_is_not_saved(filled):
    filled.execute("ALTER TABLE rooms ALTER COLUMN humidity_checked_until DROP DEFAULT")
    with pytest.raises(BackupError, match=r"rooms\.humidity_checked_until does not have"):
        saved(filled)


# --- A file that somebody has built to cause trouble. The container has only 128 MB of memory. ---


def refused_with_little_memory(data):
    tracemalloc.start()
    try:
        with pytest.raises(BackupError, match="not a complete backup"):
            backup.check(opened(data))
        assert tracemalloc.get_traced_memory()[1] < 10_000_000
    finally:
        tracemalloc.stop()


def repacked(data, change):
    """The same backup after `change(tar)`, as one compressed file again."""
    return gzip.compress(change(gzip.decompress(data)), 1)


def test_two_backups_in_one_file_are_refused(owner):
    data = saved(owner)
    refused_with_little_memory(data + data)
    refused_with_little_memory(data + gzip.compress(b""))
    refused_with_little_memory(data + b"more")
    refused_with_little_memory(data + bytes(1000))
    refused_with_little_memory(repacked(data, lambda tar: tar + tar))


def test_a_file_that_unpacks_to_a_lot_of_zeros_is_refused(owner):
    zeros = bytes(40_000_000)
    data = repacked(saved(owner), lambda tar: tar + zeros)
    assert len(data) < 1_000_000
    refused_with_little_memory(data)
    refused_with_little_memory(gzip.compress(zeros, 1))


@pytest.mark.parametrize("place", [0, 1])
@pytest.mark.parametrize("kind", [tarfile.XHDTYPE, tarfile.XGLTYPE, tarfile.GNUTYPE_LONGNAME])
def test_extended_headers_are_refused(owner, kind, place):
    entries = members(saved(owner))
    header = tarfile.TarInfo("extended")
    header.type = kind
    entries.insert(place, (header, bytes(40_000_000)))
    refused_with_little_memory(packed(entries))


def test_other_kinds_of_tar_are_refused(owner):
    data = saved(owner)

    def with_something_after_a_file(tar):
        end = tar.index(b"rooms.copy") - 1  # the padding of the manifest
        return tar[:end] + b"x" + tar[end + 1 :]

    refused_with_little_memory(repacked(data, with_something_after_a_file))
    refused_with_little_memory(repacked(data, lambda tar: tar.rstrip(b"\0")))
    entries = members(data)
    entries[1][0].type = tarfile.CONTTYPE
    refused_with_little_memory(packed(entries))
    refused_with_little_memory(gzip.compress(b"[" * 100_000))


def test_the_format_needs_no_extended_headers(filled):
    """So a tar of any size is read by the few lines that check all of it."""
    tar = gzip.decompress(saved(filled))
    names = [name for name in (b"manifest.json", b"rooms.copy") if tar.count(name) > 0]
    assert len(names) == 2
    with tarfile.open(fileobj=io.BytesIO(tar)) as archive:
        assert archive.pax_headers == {}
        assert {entry.type for entry in archive} == {tarfile.REGTYPE}
    large = tarfile.TarInfo("readings.copy")
    large.size = 10**11
    assert len(large.tobuf(tarfile.GNU_FORMAT)) == tarfile.BLOCKSIZE


def test_files_from_before_can_be_read(filled, empty):
    """They were written with the other format of tarfile, and with more zeros at the end."""
    data = packed(members(saved(filled)))
    backup.load(empty, opened(data), PASSWORDS)
    assert content(empty) == content(filled)


def test_other_columns_and_names_are_refused(filled, empty):
    data = saved(filled)

    def without_column(manifest):
        manifest["tables"][1]["columns"].remove("role")

    def with_sql(manifest):
        manifest["tables"][1]["columns"][0] = "id) FROM PROGRAM 'invented'; --"

    def without_default(manifest):
        manifest["defaults"] = {}

    for change, reason in [
        (without_column, "columns of its version"),
        (with_sql, "columns of its version"),
        (without_default, "settings of its version"),
    ]:
        # Already before deploy/server.sh stops the programs.
        with pytest.raises(BackupError, match=reason):
            backup.check(opened(with_manifest(data, change)))
        refused(empty, with_manifest(data, change), reason)


@pytest.mark.parametrize(
    "change",
    [
        lambda manifest: manifest.pop("tables"),
        lambda manifest: manifest.update(tables=[1]),
        lambda manifest: manifest.update(defaults=[]),
        lambda manifest: manifest.update(created_at="yesterday"),
        lambda manifest: manifest.update(created_at="2030-01-01"),
        lambda manifest: manifest["tables"][0].update(rows=None),
        lambda manifest: manifest["tables"][0].update(rows=True),
        lambda manifest: manifest["tables"][0].update(rows=-1),
        lambda manifest: manifest["tables"][0].update(rows=1, size=0),
        lambda manifest: manifest["tables"][0].update(size=-512),
        lambda manifest: manifest["tables"][0].update(size=10**13),
        lambda manifest: manifest["tables"][0].update(size=1.5),
        lambda manifest: manifest.update(more="x" * backup.MAX_MANIFEST),
    ],
)
def test_a_strange_manifest_is_refused(owner, change):
    with pytest.raises(BackupError, match="not a complete backup"):
        backup.check(opened(with_manifest(saved(owner), change)))


def test_the_lists_say_since_when_each_table_exists(database_url):
    with connect(database_url) as connection:
        set_up_roles(connection, PASSWORDS)
        for version in range(1, len(OURS) + 1):
            migrate(connection, OURS[:version])
            tables = {
                name
                for (name,) in connection.execute(
                    "SELECT tablename FROM pg_tables WHERE schemaname = 'hcr'"
                )
            }
            lists = backup.SAVED | backup.LEFT_OUT
            assert tables == {name for name, since in lists.items() if since <= version}
            backup._columns(connection, version)  # fails if COLUMNS is not up to date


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
