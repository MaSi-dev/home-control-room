"""Databases for the tests. They need TEST_DATABASE_URL, a PostgreSQL server for tests.

The user in the URL must be allowed to create databases and roles. The tests create their
own databases and delete them. The role hcr_app stays, because it belongs to the server.
"""

import os
import secrets

import psycopg
import pytest
from psycopg import sql

from home_control_room.server.database import SCHEMA
from home_control_room.server.migrate import load_migrations, migrate, set_up_app_role

APP_PASSWORD = f"invented {secrets.token_hex(8)}"


@pytest.fixture
def database_url():
    """Return the URL of a new, empty database."""
    server = os.environ.get("TEST_DATABASE_URL", "")
    if not server:
        if os.environ.get("CI"):
            pytest.fail("TEST_DATABASE_URL is missing. These tests must not be skipped in CI.")
        pytest.skip("needs TEST_DATABASE_URL")
    name = f"hcr_test_{secrets.token_hex(6)}"
    with psycopg.connect(server, autocommit=True) as connection:
        connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        yield psycopg.conninfo.make_conninfo(server, dbname=name)
        connection.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


def connect(url, **options):
    return psycopg.connect(url, autocommit=True, options=f"-c search_path={SCHEMA}", **options)


@pytest.fixture
def owner(database_url):
    """A connection of the owner to a database with all tables."""
    with connect(database_url) as connection:
        set_up_app_role(connection, APP_PASSWORD)
        migrate(connection, load_migrations())
        yield connection


@pytest.fixture
def app(owner, database_url):
    """A connection of the programs to the same database."""
    with connect(database_url, user="hcr_app", password=APP_PASSWORD) as connection:
        yield connection
