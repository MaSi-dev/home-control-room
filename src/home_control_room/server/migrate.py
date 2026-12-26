"""Bring the database to the version that this program needs.

Each file in `migrations` is one step. It runs once, in one transaction, and must never be
changed after that. To change the tables, add a file with the next number.
"""

import hashlib
import importlib.resources
import logging
import os
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from importlib.resources.abc import Traversable

import psycopg
from psycopg import sql

from home_control_room.mqtt import SettingsError, read_secret
from home_control_room.server.database import (
    API_ROLE,
    OLD_ROLE,
    SCHEMA,
    WORKER_ROLE,
    connection_options,
)

# Any fixed number. It stops two migrations from running at the same time.
LOCK = 4_872_114

logger = logging.getLogger(__name__)


class MigrationError(Exception):
    """The migration files and the database do not fit together."""


@dataclass(frozen=True, slots=True)
class Migration:
    version: int
    name: str
    script: str

    @property
    def checksum(self) -> str:
        return hashlib.sha256(self.script.encode()).hexdigest()


def load_migrations(folder: Traversable | None = None) -> list[Migration]:
    """Return all migrations in order. The files are numbered 0001, 0002 and so on."""
    folder = folder or importlib.resources.files(__package__) / "migrations"
    files = sorted(
        (file for file in folder.iterdir() if file.name.endswith(".sql")),
        key=lambda file: file.name,
    )
    migrations = []
    for version, file in enumerate(files, start=1):
        if not file.name.startswith(f"{version:04}_"):
            raise MigrationError(f"expected the migration {version:04}, but found {file.name}")
        migrations.append(Migration(version, file.name, file.read_text(encoding="utf-8")))
    return migrations


def set_up_roles(connection: psycopg.Connection, passwords: Mapping[str, str]) -> None:
    """Create the roles of the programs if they are missing, and set their passwords."""
    with connection.transaction():
        rows = connection.execute("SELECT rolname FROM pg_roles").fetchall()
        for role in {OLD_ROLE, *passwords} - {name for (name,) in rows}:
            connection.execute(sql.SQL("CREATE ROLE {}").format(sql.Identifier(role)))
        for role, password in passwords.items():
            # Hashed here, because PostgreSQL writes statements that fail to its log.
            hashed = connection.pgconn.encrypt_password(
                password.encode(), role.encode(), b"scram-sha-256"
            ).decode()
            connection.execute(
                sql.SQL("ALTER ROLE {} LOGIN PASSWORD {}").format(
                    sql.Identifier(role), sql.Literal(hashed)
                )
            )


def retire_old_role(connection: psycopg.Connection) -> None:
    """Nobody can log in with it any more. Only after the migration, which can still fail."""
    connection.execute(
        sql.SQL("ALTER ROLE {} NOLOGIN PASSWORD NULL").format(sql.Identifier(OLD_ROLE))
    )


def migrate(connection: psycopg.Connection, migrations: Sequence[Migration]) -> int:
    """Run all migrations that are missing in the database. Return their number."""
    connection.execute("SELECT pg_advisory_lock(%s)", [LOCK])
    try:
        applied = _applied(connection)
        _check(applied, migrations)
        missing = migrations[len(applied) :]
        for migration in missing:
            _apply(connection, migration)
        return len(missing)
    finally:
        connection.execute("SELECT pg_advisory_unlock(%s)", [LOCK])


def _applied(connection: psycopg.Connection) -> list[tuple[int, str]]:
    with connection.transaction():
        connection.execute(sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(SCHEMA)))
        connection.execute(
            sql.SQL(
                """
                CREATE TABLE IF NOT EXISTS {} (
                    version integer PRIMARY KEY,
                    name text NOT NULL,
                    checksum text NOT NULL,
                    applied_at timestamptz NOT NULL DEFAULT now()
                )
                """
            ).format(_TABLE)
        )
    return connection.execute(
        sql.SQL("SELECT version, checksum FROM {} ORDER BY version").format(_TABLE)
    ).fetchall()


def _check(applied: Sequence[tuple[int, str]], migrations: Sequence[Migration]) -> None:
    if len(applied) > len(migrations):
        raise MigrationError(
            f"the database has version {len(applied)}, but this program knows only version "
            f"{len(migrations)}. Install a newer version of the program."
        )
    for (version, checksum), migration in zip(applied, migrations, strict=False):
        if (version, checksum) != (migration.version, migration.checksum):
            raise MigrationError(
                f"{migration.name} was changed after it ran in this database. "
                "Undo the change and add a new file instead."
            )


def _apply(connection: psycopg.Connection, migration: Migration) -> None:
    with connection.transaction():
        connection.execute(sql.SQL("SET LOCAL search_path = {}").format(sql.Identifier(SCHEMA)))
        connection.execute(migration.script)
        connection.execute(
            sql.SQL("INSERT INTO {} (version, name, checksum) VALUES (%s, %s, %s)").format(_TABLE),
            [migration.version, migration.name, migration.checksum],
        )
    logger.info("applied %s", migration.name)


_TABLE = sql.Identifier(SCHEMA, "schema_migrations")


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    try:
        migrations = load_migrations()
        passwords = {
            API_ROLE: read_secret(os.environ, "HCR_DB_API_PASSWORD_FILE"),
            WORKER_ROLE: read_secret(os.environ, "HCR_DB_WORKER_PASSWORD_FILE"),
        }
        with psycopg.connect(**connection_options(os.environ)) as connection:
            set_up_roles(connection, passwords)
            count = migrate(connection, migrations)
            retire_old_role(connection)
    except (MigrationError, SettingsError, psycopg.Error) as error:
        logger.error("%s", error)
        return 1
    logger.info("the database is up to date (version %d, %d new)", len(migrations), count)
    return 0


if __name__ == "__main__":
    sys.exit(main())
