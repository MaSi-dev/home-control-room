"""Sessions of logged-in users. The database knows only the hash of a token."""

import hashlib
import hmac
import secrets
from datetime import timedelta

import psycopg
from psycopg.rows import class_row

from home_control_room.server.accounts import USER_COLUMNS, User

MAX_AGE = timedelta(days=30)
MAX_IDLE = timedelta(days=7)
# The last use is only this exact, which saves writes to the SD card.
USE_STEP = timedelta(minutes=10)

_ALIVE = "created_at > now() - %(max_age)s AND last_used_at > now() - %(max_idle)s"
_LIFETIME = {"max_age": MAX_AGE, "max_idle": MAX_IDLE}


def _hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def csrf_token(token: str) -> str:
    """Return the CSRF token of a session. It says nothing about the token of the session."""
    return hmac.digest(token.encode(), b"csrf", "sha256").hex()


def create(connection: psycopg.Connection, user_id: int) -> str:
    token = secrets.token_urlsafe(32)  # 256 bits
    connection.execute(
        "INSERT INTO sessions (token_hash, user_id) VALUES (%s, %s)", [_hash(token), user_id]
    )
    return token


def use(connection: psycopg.Connection, token: str) -> User | None:
    """Return the user of a session that is still valid."""
    parameters = {"hash": _hash(token), "step": USE_STEP, **_LIFETIME}
    with connection.cursor(row_factory=class_row(User)) as cursor:
        user = cursor.execute(
            f"SELECT {USER_COLUMNS} FROM users WHERE active AND id = ("  # noqa: S608
            f"SELECT user_id FROM sessions WHERE token_hash = %(hash)s AND {_ALIVE})",
            parameters,
        ).fetchone()
    if user is not None:
        connection.execute(
            "UPDATE sessions SET last_used_at = now() "
            "WHERE token_hash = %(hash)s AND last_used_at < now() - %(step)s",
            parameters,
        )
    return user


def end(connection: psycopg.Connection, token: str) -> None:
    connection.execute("DELETE FROM sessions WHERE token_hash = %s", [_hash(token)])


def delete_expired(connection: psycopg.Connection) -> None:
    connection.execute(f"DELETE FROM sessions WHERE NOT ({_ALIVE})", _LIFETIME)  # noqa: S608
