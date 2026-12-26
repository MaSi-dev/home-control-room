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

# Every table must be in one of these two lists. A new table: does somebody miss its content after
# a restore? Then it belongs into the first list, after all tables that it refers to.
SAVED = (
    *("rooms", "users", "readings", "heating_readings", "light_states"),
    *("tickets", "ticket_history", "audit_log"),
)
LEFT_OUT = (
    "sessions",  # an old session must never work again
    "login_attempts",  # contains network addresses, and counts only for minutes
    "schema_migrations",  # the manifest has the version, and the migrations write it again
)
# Default values that a migration calculated, so that they are data too.
SAVED_DEFAULTS = (("rooms", "humidity_checked_until"),)

FORMAT = 1
# The first version with users, tickets and the audit log. A file that claims to be older would
# replace them by empty tables. The heating is only in files from version 7 on, and the lights from
# version 8 on. Older ones stay usable, because nothing was stored about them before.
OLDEST_VERSION = 4
RESTORE_DATABASE = "hcr_restore"
MANIFEST = "manifest.json"
MAX_MANIFEST = 1_000_000  # bytes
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
        return cls(
            name=str(content["name"]),
            columns=[str(column) for column in content["columns"]],
            rows=int(content["rows"]),
            size=int(content["size"]),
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


def _time(text: str) -> datetime:
    time = datetime.fromisoformat(text)
    if time.tzinfo is None:
        raise ValueError("a time without a time zone")
    return time.astimezone(UTC)


# --- What the database contains ---


def _columns(connection: psycopg.Connection) -> dict[str, list[str]]:
    """Return the tables to save with their columns, except those that PostgreSQL calculates."""
    rows = connection.execute(
        """
        SELECT relname, array_agg(attname::text ORDER BY attnum) FILTER (WHERE attgenerated = '')
        FROM pg_class JOIN pg_attribute ON attrelid = pg_class.oid
        WHERE relnamespace = to_regnamespace(%s) AND relkind IN ('r', 'p')
            AND attnum > 0 AND NOT attisdropped
        GROUP BY relname
        """,
        [SCHEMA],
    )
    columns = dict(rows.fetchall())
    if unknown := sorted(columns.keys() - {*SAVED, *LEFT_OUT}):
        raise BackupError(
            f"nobody decided whether a backup contains {', '.join(unknown)}. "
            "Add new tables to SAVED or LEFT_OUT in server/backup.py."
        )
    return {name: columns[name] for name in SAVED if name in columns}


def _saved_defaults(connection: psycopg.Connection) -> dict[str, datetime]:
    values = {}
    for table, column in SAVED_DEFAULTS:
        row = connection.execute(
            "SELECT pg_get_expr(adbin, adrelid) FROM pg_attrdef JOIN pg_attribute "
            "ON attrelid = adrelid AND attnum = adnum WHERE adrelid = to_regclass(%s) "
            "AND attname = %s",
            [f"{SCHEMA}.{table}", column],
        ).fetchone()
        if row is not None:
            (values[f"{table}.{column}"],) = connection.execute(
                sql.SQL("SELECT " + row[0])
            ).fetchone()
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
        columns = _columns(connection)
        manifest = Manifest(
            created_at=datetime.now(UTC),
            migrations=checksums,
            defaults=_saved_defaults(connection),
            tables=[_measure(connection, name, columns[name]) for name in columns],
        )
        with (
            gzip.GzipFile(fileobj=file, mode="wb", compresslevel=COMPRESSION) as compressed,
            tarfile.open(fileobj=compressed, mode="w|", bufsize=BLOCK) as archive,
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
    *(ValueError, LookupError, TypeError, AttributeError),  # in the manifest
)


@contextmanager
def _reading() -> Iterator[None]:
    """Everything that can be wrong with a file means the same: it is not our backup."""
    try:
        yield
    except _WRONG_FILE:
        raise BackupError("this is not a complete backup.") from None


class BackupFile:
    """Reads a backup from its start to its end, and checks every part of it."""

    def __init__(self, file: io.BufferedReader) -> None:
        if file.peek(5)[:5] == b"PGDMP":
            raise BackupError(
                "this backup is from an old version of the server, which used another format. "
                "Restore it with that version, for example the commit 8310750, and then update."
            )
        with _reading():
            self._gzip = gzip.GzipFile(fileobj=file)
            self._archive = tarfile.open(fileobj=self._gzip, mode="r|", bufsize=BLOCK)  # noqa: SIM115
            entry = self._next(MANIFEST)
            if entry.size > MAX_MANIFEST:
                raise ValueError
            self.manifest = Manifest.from_json(self._archive.extractfile(entry).read())
            if len(self.manifest.migrations) < OLDEST_VERSION:
                raise ValueError
        check_history(self.manifest.migrations, load_migrations(), of="the backup")

    def _next(self, name: str) -> tarfile.TarInfo:
        entry = self._archive.next()
        if entry is None or entry.name != name or not entry.isreg():
            raise ValueError
        return entry

    def tables(self) -> Iterator[tuple[Table, Iterator[bytes]]]:
        """Return each table with its content. The content must be read before the next table."""
        for table in self.manifest.tables:
            yield table, self._content(table)
        with _reading():
            if self._archive.next() is not None:
                raise ValueError
            while self._gzip.read(BLOCK):  # the end contains a checksum of the whole file
                pass

    def _content(self, table: Table) -> Iterator[bytes]:
        rows = size = 0
        checksum = hashlib.sha256()
        with _reading():
            content = self._archive.extractfile(self._next(_file_name(table.name)))
        while True:
            with _reading():
                block = content.read(BLOCK)
            if not block:
                break
            rows += block.count(b"\n")
            size += len(block)
            checksum.update(block)
            yield block
        if (rows, size, checksum.hexdigest()) != (table.rows, table.size, table.sha256):
            raise BackupError(f"the content of {table.name} was changed or is incomplete.")


def check(file: io.BufferedReader) -> Manifest:
    """Read the whole file. Only `load` notices whether it has the right tables and columns."""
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

    columns = _columns(connection)
    in_file = [(table.name, table.columns) for table in manifest.tables]
    if dict(in_file) != columns or len(in_file) != len(columns):
        raise BackupError("it does not have the tables of its version.")
    if manifest.defaults.keys() != _saved_defaults(connection).keys():
        raise BackupError("it does not have the settings of its version.")
    for table, content in backup.tables():
        _copy_in(connection, table, columns, content)
    for name in columns:
        _continue_numbers(connection, name)
    for table, column in SAVED_DEFAULTS:
        if (value := manifest.defaults.get(f"{table}.{column}")) is not None:
            connection.execute(
                sql.SQL("ALTER TABLE {} ALTER COLUMN {} SET DEFAULT {}").format(
                    _name(table), sql.Identifier(column), sql.Literal(value)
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
