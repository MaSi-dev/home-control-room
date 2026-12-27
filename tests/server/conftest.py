"""Databases for the tests. They need TEST_DATABASE_URL, a PostgreSQL server for tests.

The user in the URL must be allowed to create databases and roles. The tests create their
own databases and delete them. The roles stay, because they belong to the server.
"""

import os
import secrets
from contextlib import contextmanager

import argon2
import psycopg
import pytest
from psycopg import sql
from psycopg_pool import ConnectionPool
from support.browser import password_of

from home_control_room.server import accounts
from home_control_room.server.database import API_ROLE, SCHEMA, WORKER_ROLE
from home_control_room.server.migrate import load_migrations, migrate, set_up_roles
from home_control_room.server.passwords import Passwords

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


@pytest.fixture(scope="session")
def migrated_database():
    """The name of a database with all tables. Copying it is faster than all migrations."""
    with new_database() as url:
        server = os.environ["TEST_DATABASE_URL"]
        with psycopg.connect(server, autocommit=True) as lock, connect(url) as connection:
            # The roles belong to the whole server, and other tests may start at the same time.
            lock.execute("SELECT pg_advisory_lock(4872114)")
            set_up_roles(connection, PASSWORDS)
            migrate(connection, load_migrations())
        yield psycopg.conninfo.conninfo_to_dict(url)["dbname"]


@pytest.fixture
def database_url(request):
    """The URL of a new database. It is empty, unless the test also uses `owner`."""
    template = None
    if "owner" in request.fixturenames:
        template = request.getfixturevalue("migrated_database")
    with new_database(template) as url:
        yield url


@pytest.fixture
def owner(database_url):
    """A connection of the owner to a database with all tables."""
    with connect(database_url) as connection:
        yield connection


@pytest.fixture
def app(owner, database_url):
    """A connection of the API to the same database."""
    with connect(database_url, user=API_ROLE, password=PASSWORDS[API_ROLE]) as connection:
        yield connection


@pytest.fixture
def worker_db(owner, database_url):
    """A connection of the worker to the same database."""
    with connect(database_url, user=WORKER_ROLE, password=PASSWORDS[WORKER_ROLE]) as connection:
        yield connection


@pytest.fixture(scope="session")
def passwords():
    """The real algorithm with the smallest possible work, so that the tests are fast."""
    return Passwords(argon2.PasswordHasher(time_cost=1, memory_cost=8, parallelism=1))


@pytest.fixture
def pool(owner, database_url):
    """Closed. The API opens it."""
    login = {"user": API_ROLE, "password": PASSWORDS[API_ROLE]}
    kwargs = {"autocommit": True, "options": OPTIONS, **login}
    pool = ConnectionPool(
        database_url, kwargs=kwargs, min_size=1, max_size=5, open=False, timeout=5
    )
    yield pool
    pool.close()


@pytest.fixture
def add_user(owner, passwords):
    """Create a user whose password is `invented NAME word`."""

    def add(username, role="resident", *, must_change_password=False, active=True):
        with passwords.slot() as hasher:
            password_hash = hasher.hash(password_of(username))
        with owner.transaction():
            user = accounts.add(
                owner,
                None,
                username=username,
                display_name=username.title(),
                role=role,
                password_hash=password_hash,
                must_change_password=must_change_password,
            )
        if not active:
            owner.execute("UPDATE users SET active = false WHERE id = %s", [user.id])
        return user

    return add
