"""Save the database in a file, and load such a file into a second database.

    python -m home_control_room.server.backup save >FILE    all tables, from the same moment
    python -m home_control_room.server.backup check <FILE   read all of it, without a database
    python -m home_control_room.server.backup load <FILE    into the new database `hcr_restore`

deploy/server.sh runs these commands and replaces the real database, which `load` never touches.

A backup is a compressed tar file. It starts with manifest.json, followed by one file for each
table in the text format of COPY. It contains no SQL, so it cannot run any commands. Loading it
creates the tables with our own migrations, and takes all names from there. Only the data comes
from the file.
"""

import argparse
import dataclasses
import gzip
import hashlib
import io
import json
import logging
import os
import sys
import tarfile
import zlib
from collections.abc import Iterator, Mapping, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import IO

import psycopg
from psycopg import sql

from home_control_room.mqtt import SettingsError
from home_control_room.server import demo
from home_control_room.server.database import SCHEMA, connection_options
from home_control_room.server.migrate import (
    MigrationError,
    check_history,
    load_migrations,
    migrate,
    role_passwords,
    set_up_roles,
)

# Every table must be in one of these two lists, with the number of the migration that creates it. A
# new table: does somebody miss its content after a restore? Then it belongs into the first list,
# after all tables that it refers to.
SAVED = {
    "rooms": 1,
    "users": 2,
    "readings": 1,
    "heating_readings": 7,
    "light_states": 8,
    "tickets": 4,
    "ticket_history": 4,
    "audit_log": 2,
}
LEFT_OUT = {
    "sessions": 2,  # an old session must never work again
    "login_attempts": 2,  # contains network addresses, and counts only for minutes
    "known_devices": 9,  # after a restore, every browser must show again that it knows the password
    "schema_migrations": 1,  # the manifest has the version, and the migrations write it again
}
# The columns of the saved tables and their types, with the number of the migration that adds them,
# in the order of the tables. Without this, somebody would notice only while restoring that a column
# is missing, or never that a value was rounded. Columns that PostgreSQL calculates are not here.
COLUMNS = {
    "rooms": {
        1: ["id integer", "name text", "created_at timestamp with time zone"],
        3: ["last_rejected_at timestamp with time zone"],
        4: [
            "humidity_open_above numeric(4,1)",
            "humidity_close_below numeric(4,1)",
            "humidity_minutes smallint",
            "humidity_checked_until timestamp with time zone",
        ],
        6: [
            "humidity_reset_at timestamp with time zone",
            "humidity_paused_until timestamp with time zone",
        ],
        7: ["had_sensor boolean"],
    },
    "users": {
        2: [
            "id integer",
            "username text",
            "display_name text",
            "role text",
            "active boolean",
            "password_hash text",
            "password_changed_at timestamp with time zone",
            "must_change_password boolean",
            "created_at timestamp with time zone",
            "last_login_at timestamp with time zone",
        ],
    },
    "readings": {
        1: [
            "room_id integer",
            "measured_at timestamp with time zone",
            "temperature numeric(4,1)",
            "humidity numeric(4,1)",
            "battery smallint",
            "rssi smallint",
        ],
        4: ["clock_was_wrong boolean"],
    },
    "heating_readings": {
        7: [
            "room_id integer",
            "measured_at timestamp with time zone",
            "temperature numeric(4,1)",
            "target_temperature numeric(4,1)",
            "valve_position smallint",
            "clock_was_wrong boolean",
        ],
    },
    "light_states": {
        8: [
            "room_id integer",
            "light text",
            "changed_at timestamp with time zone",
            "confirmed_at timestamp with time zone",
            "is_reachable boolean",
            "is_on boolean",
            "brightness smallint",
        ],
    },
    "tickets": {
        4: [
            "id integer",
            "room_id integer",
            "status text",
            "priority text",
            "assignee_id integer",
            "opened_at timestamp with time zone",
            "closed_at timestamp with time zone",
            "version integer",
            "open_above numeric(4,1)",
            "close_below numeric(4,1)",
            "minutes smallint",
            "highest_humidity numeric(4,1)",
        ],
        6: [
            "reopened_at timestamp with time zone",
            "counts_from timestamp with time zone",
            "highest_before numeric(4,1)",
        ],
    },
    "ticket_history": {
        4: [
            "id bigint",
            "ticket_id integer",
            "time timestamp with time zone",
            "actor_id integer",
            "kind text",
            "changes jsonb",
            "text text",
        ]
    },
    "audit_log": {
        2: [
            "id bigint",
            "time timestamp with time zone",
            "actor_id integer",
            "action text",
            "target text",
            "details jsonb",
        ]
    },
}
# Default values that a migration calculated, so that they are data too.
SAVED_DEFAULTS = {"rooms.humidity_checked_until": 4}

FORMAT = 1
# This format is newer than version 4. A file that claims to be older has no tickets or no audit
# log, and would replace them by empty ones.
OLDEST_VERSION = 4
RESTORE_DATABASE = "hcr_restore"
MANIFEST = "manifest.json"
MAX_MANIFEST = 100_000  # bytes
MAX_END = 64 * 1024  # bytes; after the last file, tar writes some zeros
MAX_SIZE = 10**12  # bytes of one table; deploy/server.sh calculates with this
BLOCK = 256 * 1024  # bytes; the program has only 128 MB of memory
COMPRESSION = 4  # of 9; more takes much longer and saves little

logger = logging.getLogger(__name__)


class BackupError(Exception):
    """The backup cannot be written, or this file cannot be used."""


@dataclass(frozen=True, slots=True)
class Table:
    name: str
    columns: list[str]
    rows: int
    size: int  # bytes
    sha256: str

    @classmethod
    def from_json(cls, content: Mapping[str, object]) -> "Table":
        size = _number(content["size"], MAX_SIZE)
        return cls(
            name=str(content["name"]),
            columns=[str(column) for column in content["columns"]],
            rows=_number(content["rows"], size),  # each row has at least a line break
            size=size,
            sha256=str(content["sha256"]),
        )


@dataclass(frozen=True, slots=True)
class Manifest:
    created_at: datetime
    migrations: list[str]  # the checksums of all migrations that ran, so this is also the version
    defaults: dict[str, datetime]
    tables: list[Table]

    def to_json(self) -> bytes:
        content = {"format": FORMAT, **dataclasses.asdict(self)}
        return json.dumps(content, indent=2, default=datetime.isoformat).encode()

    @classmethod
    def from_json(cls, text: bytes) -> "Manifest":
        content = json.loads(text)
        if content["format"] != FORMAT:
            raise BackupError("the backup has the format of another version of the server.")
        return cls(
            created_at=_time(content["created_at"]),
            migrations=[str(checksum) for checksum in content["migrations"]],
            defaults={name: _time(value) for name, value in content["defaults"].items()},
            tables=[Table.from_json(table) for table in content["tables"]],
        )

    def __str__(self) -> str:
        rows = {table.name: table.rows for table in self.tables}
        return (
            f"from {self.created_at:%Y-%m-%d %H:%M} UTC, with {rows.get('readings', 0)} readings "
            f"and tables of version {len(self.migrations)}"
        )


def _number(value: object, highest: int) -> int:
    if type(value) is not int or not 0 <= value <= highest:
        raise ValueError
    return value


def _time(text: str) -> datetime:
    time = datetime.fromisoformat(text)
    if time.tzinfo is None:
        raise ValueError("a time without a time zone")
    return time.astimezone(UTC)


# --- What the database contains ---


def _tables(names: Mapping[str, int], version: int) -> dict[str, int]:
    """Return the part of one of the lists above that exists in this version."""
    return {name: since for name, since in names.items() if since <= version}


def _expected_columns(version: int) -> dict[str, list[str]]:
    """Return the saved tables of this version with their columns, without the types."""
    return {
        name: [column.split(" ", 1)[0] for column in columns]
        for name, columns in _expected_types(version).items()
    }


def _expected_types(version: int) -> dict[str, list[str]]:
    return {
        name: [
            column
            for since, added in sorted(COLUMNS[name].items())
            if since <= version
            for column in added
        ]
        for name in _tables(SAVED, version)
    }


def _columns(connection: psycopg.Connection, version: int) -> dict[str, list[str]]:
    """Return the tables to save with their columns, except those that PostgreSQL calculates.

    The database must have exactly what our migrations made, or a restore would not work.
    """
    rows = connection.execute(
        """
        SELECT relname, coalesce(
            array_agg(attname || ' ' || format_type(atttypid, atttypmod) ORDER BY attnum)
                FILTER (WHERE attgenerated = ''), '{}'
        )
        FROM pg_class LEFT JOIN pg_attribute
            ON attrelid = pg_class.oid AND attnum > 0 AND NOT attisdropped
        WHERE relnamespace = to_regnamespace(%s) AND relkind IN ('r', 'p')
        GROUP BY relname
        """,
        [SCHEMA],
    )
    columns = dict(rows.fetchall())
    expected = _tables(SAVED | LEFT_OUT, version)
    if missing := sorted(expected.keys() - columns.keys()):
        raise BackupError(f"the database is damaged. It does not have {', '.join(missing)}.")
    if unknown := sorted(columns.keys() - expected.keys()):
        raise BackupError(
            f"nobody decided whether a backup contains {', '.join(unknown)}. "
            "Add new tables to SAVED or LEFT_OUT in server/backup.py."
        )
    saved = _expected_types(version)
    if wrong := sorted(name for name in saved if columns[name] != saved[name]):
        raise BackupError(
            f"the database does not have the columns of its version in {', '.join(wrong)}. "
            "Somebody has changed the tables, or COLUMNS in server/backup.py is not up to date."
        )
    return _expected_columns(version)


def _saved_defaults(connection: psycopg.Connection, version: int) -> dict[str, datetime]:
    values = {}
    for name in _tables(SAVED_DEFAULTS, version):
        table, column = name.split(".")
        row = connection.execute(
            "SELECT pg_get_expr(adbin, adrelid) FROM pg_attrdef JOIN pg_attribute "
            "ON attrelid = adrelid AND attnum = adnum WHERE adrelid = to_regclass(%s) "
            "AND attname = %s",
            [f"{SCHEMA}.{table}", column],
        ).fetchone()
        if row is None:
            raise BackupError(f"the database is damaged. {name} does not have its default value.")
        (values[name],) = connection.execute(sql.SQL("SELECT " + row[0])).fetchone()
    return values


def _name(table: str) -> sql.Identifier:
    return sql.Identifier(SCHEMA, table)


def _names(columns: Sequence[str]) -> sql.Composed:
    return sql.SQL(", ").join(map(sql.Identifier, columns))


# --- Save ---


def save(connection: psycopg.Connection, file: IO[bytes]) -> None:
    """Write everything as it was at one moment, also while the programs go on working.

    The manifest comes first and contains the size of each table. So this reads each table twice:
    first to measure it, then to write it.
    """
    connection.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
    connection.read_only = True
    with connection.transaction():
        # Otherwise PostgreSQL can start in the middle of a table, and the two times would differ.
        connection.execute("SET LOCAL synchronize_seqscans = off")
        checksums = _checksums(connection)
        check_history(checksums, load_migrations(), of="the database")
        columns = _columns(connection, len(checksums))
        manifest = Manifest(
            created_at=datetime.now(UTC),
            migrations=checksums,
            defaults=_saved_defaults(connection, len(checksums)),
            tables=[_measure(connection, name, columns[name]) for name in columns],
        )
        with (
            gzip.GzipFile(fileobj=file, mode="wb", compresslevel=COMPRESSION) as compressed,
            # GNU_FORMAT never needs a second header, whatever the size of a table is.
            tarfile.open(
                fileobj=compressed, mode="w|", bufsize=BLOCK, format=tarfile.GNU_FORMAT
            ) as archive,
        ):
            text = manifest.to_json()
            _add(archive, manifest, MANIFEST, len(text), io.BytesIO(text))
            for table in manifest.tables:
                # An open COPY blocks its connection. So it must end, also after an error here.
                with closing(_copy_out(connection, table.name, table.columns)) as blocks:
                    content = io.BufferedReader(_BlockStream(blocks), BLOCK)
                    _add(archive, manifest, _file_name(table.name), table.size, content)
                    if content.read(1):
                        raise BackupError(f"{table.name} changed while it was saved.")


def _checksums(connection: psycopg.Connection) -> list[str]:
    rows = connection.execute(
        sql.SQL("SELECT checksum FROM {} ORDER BY version").format(_name("schema_migrations"))
    )
    return [checksum for (checksum,) in rows]


def _measure(connection: psycopg.Connection, name: str, columns: list[str]) -> Table:
    rows = size = 0
    checksum = hashlib.sha256()
    for block in _copy_out(connection, name, columns):
        rows += block.count(b"\n")  # COPY writes a line break inside of a text as \n
        size += len(block)
        checksum.update(block)
    return Table(name, columns, rows, size, checksum.hexdigest())


def _copy_out(connection: psycopg.Connection, name: str, columns: Sequence[str]) -> Iterator[bytes]:
    statement = sql.SQL("COPY {} ({}) TO STDOUT WITH (ENCODING 'UTF8')").format(
        _name(name), _names(columns)
    )
    with connection.cursor() as cursor, cursor.copy(statement) as copy:
        rows, size = [], 0
        for row in copy:
            rows.append(row)
            size += len(row)
            if size >= BLOCK:
                yield b"".join(rows)
                rows, size = [], 0
        if rows:
            yield b"".join(rows)


class _BlockStream(io.RawIOBase):
    """Makes a file out of blocks, because tarfile only accepts files."""

    def __init__(self, blocks: Iterator[bytes]) -> None:
        self._blocks = blocks
        self._rest = memoryview(b"")

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: memoryview) -> int:
        if not self._rest:
            self._rest = memoryview(next(self._blocks, b""))
        count = min(len(buffer), len(self._rest))
        buffer[:count] = self._rest[:count]
        self._rest = self._rest[count:]
        return count


def _add(
    archive: tarfile.TarFile, manifest: Manifest, name: str, size: int, content: IO[bytes]
) -> None:
    entry = tarfile.TarInfo(name)
    entry.size = size
    entry.mtime = int(manifest.created_at.timestamp())
    entry.mode = 0o600
    archive.addfile(entry, content)


def _file_name(table: str) -> str:
    return f"{table}.copy"


# --- Read ---

_WRONG_FILE = (
    *(tarfile.TarError, zlib.error, EOFError, OSError),
    *(ValueError, LookupError, TypeError, AttributeError, RecursionError),  # in the manifest
)


@contextmanager
def _reading() -> Iterator[None]:
    """Everything that can be wrong with a file means the same: it is not our backup."""
    try:
        yield
    except _WRONG_FILE:
        raise BackupError("this is not a complete backup.") from None


class _Unpacked:
    """The content of a compressed file, in small pieces. A few bytes can unpack to gigabytes."""

    def __init__(self, file: IO[bytes]) -> None:
        self._file = file
        self._gzip = zlib.decompressobj(wbits=16 + zlib.MAX_WBITS)

    def some(self, limit: int) -> bytes:
        """Return at least one byte. Only the end of the file has none."""
        while not self._gzip.eof:
            packed = self._gzip.unconsumed_tail or self._file.read(BLOCK)
            if not packed:
                raise EOFError
            if content := self._gzip.decompress(packed, limit):
                return content
        # The module gzip would go on with a second file that somebody has added.
        if self._gzip.unused_data or self._file.read(1):
            raise ValueError
        return b""

    def exactly(self, size: int) -> bytes:
        content = bytearray()
        while len(content) < size:
            piece = self.some(size - len(content))
            if not piece:
                raise EOFError
            content += piece
        return bytes(content)


class BackupFile:
    """Reads a backup from its start to its end, and checks every part of it.

    It reads the tar format itself. The module tarfile follows everything that this format allows,
    for example names of any length, and ignores what comes after the end. We need only one header
    with 512 bytes for each file, and know all files in advance.
    """

    def __init__(self, file: io.BufferedReader) -> None:
        if file.peek(5)[:5] == b"PGDMP":
            raise BackupError(
                "this backup is from an old version of the server, which used another format. "
                "Restore it with that version, for example the commit 8310750, and then update."
            )
        self._content = _Unpacked(file)
        with _reading():
            size = self._header(MANIFEST)
            if size > MAX_MANIFEST:
                raise ValueError
            self.manifest = Manifest.from_json(self._content.exactly(size))
            self._padding(size)
        version = len(self.manifest.migrations)
        check_history(self.manifest.migrations, load_migrations(), of="the backup")
        if version < OLDEST_VERSION:
            raise BackupError("this is not a complete backup.")
        if [table.name for table in self.manifest.tables] != list(_tables(SAVED, version)):
            raise BackupError("it does not have the tables of its version.")
        if {one.name: one.columns for one in self.manifest.tables} != _expected_columns(version):
            raise BackupError("it does not have the columns of its version.")
        if self.manifest.defaults.keys() != _tables(SAVED_DEFAULTS, version).keys():
            raise BackupError("it does not have the settings of its version.")

    def _header(self, name: str) -> int:
        """Return the size of the next file, which must have this name."""
        entry = tarfile.TarInfo.frombuf(self._content.exactly(tarfile.BLOCKSIZE), "utf-8", "strict")
        if entry.name != name or entry.type != tarfile.REGTYPE or entry.size < 0:
            raise ValueError
        return entry.size

    def _padding(self, size: int) -> None:
        if any(self._content.exactly(-size % tarfile.BLOCKSIZE)):
            raise ValueError

    def tables(self) -> Iterator[tuple[Table, Iterator[bytes]]]:
        """Return each table with its content. The content must be read before the next table."""
        for table in self.manifest.tables:
            yield table, self._table(table)
        with _reading():
            size = 0
            while zeros := self._content.some(BLOCK):
                size += len(zeros)
                if any(zeros) or size > MAX_END:
                    raise ValueError
            if size < 2 * tarfile.BLOCKSIZE:
                raise ValueError

    def _table(self, table: Table) -> Iterator[bytes]:
        rows = size = 0
        checksum = hashlib.sha256()
        with _reading():
            if self._header(_file_name(table.name)) != table.size:
                raise ValueError
        while size < table.size:
            with _reading():
                block = self._content.some(min(BLOCK, table.size - size))
                if not block:
                    raise EOFError
            rows += block.count(b"\n")
            size += len(block)
            checksum.update(block)
            yield block
        with _reading():
            self._padding(table.size)
        if (rows, checksum.hexdigest()) != (table.rows, table.sha256):
            raise BackupError(f"the content of {table.name} was changed or is incomplete.")


def check(file: io.BufferedReader) -> Manifest:
    """Read the whole file."""
    backup = BackupFile(file)
    for _, content in backup.tables():
        for _ in content:
            pass
    return backup.manifest


# --- Load ---


def load(
    connection: psycopg.Connection, file: io.BufferedReader, passwords: Mapping[str, str]
) -> Manifest:
    """Fill an empty database and bring it to our version. After an error, throw it away."""
    backup = BackupFile(file)
    manifest = backup.manifest
    migrations = load_migrations()
    set_up_roles(connection, passwords)
    migrate(connection, migrations[: len(manifest.migrations)])

    columns = _columns(connection, len(manifest.migrations))
    for table, content in backup.tables():
        _copy_in(connection, table, columns, content)
    for name in columns:
        _continue_numbers(connection, name)
    for name in _tables(SAVED_DEFAULTS, len(manifest.migrations)):
        table, column = name.split(".")
        connection.execute(
            sql.SQL("ALTER TABLE {} ALTER COLUMN {} SET DEFAULT {}").format(
                _name(table), sql.Identifier(column), sql.Literal(manifest.defaults[name])
            )
        )

    migrate(connection, migrations)
    if demo.is_demo(connection):
        # Nobody should log in here with a password that was shown on a screen.
        raise BackupError("this is a backup of the demo.")
    connection.execute("ANALYZE")  # otherwise the first queries would be slow
    return manifest


def _copy_in(
    connection: psycopg.Connection,
    table: Table,
    columns: Mapping[str, list[str]],
    content: Iterator[bytes],
) -> None:
    (name,) = (name for name in columns if name == table.name)  # ours, not the one from the file
    statement = sql.SQL("COPY {} ({}) FROM STDIN WITH (ENCODING 'UTF8')").format(
        _name(name), _names(columns[name])
    )
    try:
        with connection.cursor() as cursor:
            with cursor.copy(statement) as copy:
                for block in content:
                    copy.write(block)
            rows = cursor.rowcount
    except (psycopg.DataError, psycopg.IntegrityError) as error:
        # The full text would contain the data.
        raise BackupError(f"the data of {name} is not valid ({type(error).__name__}).") from None
    if rows != table.rows:
        raise BackupError(f"only {rows} of {table.rows} rows of {name} could be loaded.")


def _continue_numbers(connection: psycopg.Connection, name: str) -> None:
    """New rows must not get the IDs of the loaded ones."""
    rows = connection.execute(
        "SELECT attname FROM pg_attribute WHERE attrelid = to_regclass(%s) AND attidentity <> ''",
        [f"{SCHEMA}.{name}"],
    )
    for (column,) in rows.fetchall():
        connection.execute(
            sql.SQL(
                "SELECT setval(pg_get_serial_sequence({}, {}), coalesce(max({column}), 1), "
                "max({column}) IS NOT NULL) FROM {table}"
            ).format(f"{SCHEMA}.{name}", column, column=sql.Identifier(column), table=_name(name))
        )


def load_into_new_database(environment: Mapping[str, str], file: io.BufferedReader) -> Manifest:
    options = connection_options(environment)
    passwords = role_passwords(environment)
    with psycopg.connect(**options, dbname="postgres") as server:
        name = sql.Identifier(RESTORE_DATABASE)
        server.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(name))
        server.execute(sql.SQL("CREATE DATABASE {}").format(name))
    with psycopg.connect(**options, dbname=RESTORE_DATABASE) as connection:
        return load(connection, file, passwords)


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Save the database, or load a backup.")
    parser.add_argument("command", choices=["save", "check", "load"])
    command = parser.parse_args(arguments).command
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    try:
        if command == "save":
            with psycopg.connect(**connection_options(os.environ)) as connection:
                save(connection, sys.stdout.buffer)
        elif command == "check":
            manifest = check(sys.stdin.buffer)
            # The size is for deploy/server.sh, which checks the free space.
            print(sum(table.size for table in manifest.tables), manifest)
        else:
            load_into_new_database(os.environ, sys.stdin.buffer)
    except (BackupError, MigrationError, SettingsError, OSError) as error:
        logger.error("%s", error)
        return 1
    except psycopg.Error as error:
        # The full text could contain data.
        logger.error("database problem (%s)", type(error).__name__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
