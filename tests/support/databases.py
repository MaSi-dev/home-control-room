"""New databases for tests. They need TEST_DATABASE_URL, a PostgreSQL server for tests.

The user in the URL must be allowed to create databases and roles. The tests create their
own databases and delete them. The roles of the programs stay, because they belong to the server.
"""

import os
import secrets
from contextlib import contextmanager

import psycopg
import pytest
from psycopg import sql

from home_control_room.server.database import API_ROLE, SCHEMA, WORKER_ROLE

PASSWORDS = {role: f"invented {secrets.token_hex(8)}" for role in (API_ROLE, WORKER_ROLE)}
OPTIONS = f"-c search_path={SCHEMA} -c timezone=UTC"  # as in the programs


@contextmanager
def new_database(template=None):
    """Yield the URL of a new database: an empty one, or a copy."""
    server = os.environ.get("TEST_DATABASE_URL", "")
    if not server:
        if os.environ.get("CI"):
            pytest.fail("TEST_DATABASE_URL is missing. These tests must not be skipped in CI.")
        pytest.skip("needs TEST_DATABASE_URL")
    name = sql.Identifier(f"hcr_test_{secrets.token_hex(6)}")
    source = sql.Identifier(template or "template1")
    with psycopg.connect(server, autocommit=True) as connection:
        connection.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(name, source))
        yield psycopg.conninfo.make_conninfo(server, dbname=name.as_string().strip('"'))
        connection.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(name))


def connect(url, **options):
    return psycopg.connect(url, autocommit=True, options=OPTIONS, **options)
