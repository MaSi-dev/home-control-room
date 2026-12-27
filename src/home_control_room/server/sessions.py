"""Sessions of logged-in users, and what they may do. The database knows only the hash of a token.

Every change by a user goes through `change_by`.
"""

import hashlib
import hmac
import secrets
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import timedelta

import psycopg
from psycopg import sql
from psycopg.rows import class_row

from home_control_room.server.errors import Refused
from home_control_room.server.user import USER_COLUMNS, User

MAX_AGE = timedelta(days=30)
MAX_IDLE = timedelta(days=7)
# The last use is only this exact, which saves writes to the SD card.
USE_STEP = timedelta(minutes=10)

# Any fixed number, different from the other locks. See `lock`.
LOCK = 4_872_115

# Not now(), here and in all other queries: that is the begin of the transaction, which can be long
# ago after waiting for a lock.
_ALIVE = """
    created_at > statement_timestamp() - %(max_age)s
    AND last_used_at > statement_timestamp() - %(max_idle)s
"""
_LIFETIME = {"max_age": MAX_AGE, "max_idle": MAX_IDLE}


@dataclass(frozen=True, slots=True)
class Login:
    """A session that was valid at the start of the request, and its user at that time."""

    user: User
    token: str = field(repr=False)


def hash_of(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def csrf_token(token: str) -> str:
    """Return the CSRF token of a session. It says nothing about the token of the session."""
    return hmac.digest(token.encode(), b"csrf", "sha256").hex()


def create(connection: psycopg.Connection, user_id: int) -> str:
    token = secrets.token_urlsafe(32)  # 256 bits
    connection.execute(
        "INSERT INTO sessions (token_hash, user_id) VALUES (%s, %s)", [hash_of(token), user_id]
    )
    return token


def find(connection: psycopg.Connection, token: str) -> User | None:
    """Return the user of a session that is still valid."""
    with connection.cursor(row_factory=class_row(User)) as cursor:
        return cursor.execute(
            f"SELECT {USER_COLUMNS} FROM users WHERE active AND id = ("  # noqa: S608
            f"SELECT user_id FROM sessions WHERE token_hash = %(hash)s AND {_ALIVE})",
            {"hash": hash_of(token), **_LIFETIME},
        ).fetchone()


def use(connection: psycopg.Connection, token: str) -> User | None:
    """Like `find`, and remember that the session was used."""
    user = find(connection, token)
    if user is not None:
        connection.execute(
            "UPDATE sessions SET last_used_at = statement_timestamp() "
            "WHERE token_hash = %(hash)s AND last_used_at < statement_timestamp() - %(step)s",
            {"hash": hash_of(token), "step": USE_STEP},
        )
    return user


def lock(connection: psycopg.Connection) -> None:
    """Wait for all other changes by users and of users, until the end of the transaction.

    So nobody loses a right while a change that needs it is being saved, and two admins cannot
    remove each other at the same time and leave nobody.
    """
    connection.execute("SELECT pg_advisory_xact_lock(%s)", [LOCK])


def require_role(user: User, *roles: str) -> None:
    if user.must_change_password:
        raise Refused("password_change_required", "Change the temporary password first.")
    if user.role not in roles:
        raise Refused("forbidden", "This needs another role.")


@contextmanager
def change_by(
    connection: psycopg.Connection,
    login: Login,
    *roles: str,
    rows: Sequence[tuple[str, int]] = (),
) -> Iterator[User]:
    """Open the transaction for a change by a user. Every such change must use this.

    `rows` are the rows that it is going to change, each with its table and ID. Waiting for them
    can take a while, and so can the work before, for example for a password. So this first takes
    all locks. Only then it checks again that the session still exists and that the user still has
    one of the roles. Without roles, everyone may do it, also with a temporary password.
    """
    with connection.transaction():
        lock(connection)
        for table, row_id in rows:
            # The worker can still add readings to a room in the meantime.
            query = sql.SQL("SELECT FROM {} WHERE id = %s FOR NO KEY UPDATE")
            connection.execute(query.format(sql.Identifier(table)), [row_id])
        user = find(connection, login.token)
        if user is None:
            raise not_logged_in()
        if roles:
            require_role(user, *roles)
        yield user


def not_logged_in() -> Refused:
    return Refused("not_logged_in", "There is no valid session.")


def end(connection: psycopg.Connection, token: str) -> None:
    connection.execute("DELETE FROM sessions WHERE token_hash = %s", [hash_of(token)])


def end_all(connection: psycopg.Connection, user_id: int) -> None:
    connection.execute("DELETE FROM sessions WHERE user_id = %s", [user_id])


def delete_expired(connection: psycopg.Connection) -> None:
    connection.execute(f"DELETE FROM sessions WHERE NOT ({_ALIVE})", _LIFETIME)  # noqa: S608
