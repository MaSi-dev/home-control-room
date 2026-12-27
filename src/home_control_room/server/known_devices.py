"""Browsers in which a user has logged in before, recognised by a cookie of their own.

Such a cookie gives no rights. It only decides which failed logins count, see `login_limit`. So
nobody else can lock the login of this browser.
"""

import secrets
from datetime import timedelta

import psycopg

from home_control_room.server import sessions
from home_control_room.server.sessions import hash_of

MAX_AGE = timedelta(days=180)  # after the last login
MAX_PER_USER = 20


def find(connection: psycopg.Connection, token: str | None, user_id: int | None) -> bytes | None:
    """Return the hash of the token if this user has logged in with it before.

    This does the same work without a token and without a user, so that the time says nothing.
    """
    token_hash = hash_of(token or "")
    known = connection.execute(
        "SELECT FROM known_devices WHERE token_hash = %s AND user_id = %s "
        "AND NOT forgotten AND last_login_at > statement_timestamp() - %s",
        [token_hash, user_id or 0, MAX_AGE],
    ).fetchone()
    return None if known is None else token_hash


def remember(connection: psycopg.Connection, user_id: int, token: str | None) -> str:
    """The user has logged in with this browser. Return the token for its cookie.

    It keeps a token that we gave to another user of the same browser, so that both are known.
    """
    if token is None or not _may_keep(connection, user_id, token):
        token = secrets.token_urlsafe(32)  # 256 bits
    token_hash = hash_of(token)
    connection.execute(
        "INSERT INTO known_devices (token_hash, user_id, last_login_at) "
        "VALUES (%s, %s, clock_timestamp()) ON CONFLICT (token_hash, user_id) "
        "DO UPDATE SET last_login_at = excluded.last_login_at, login_number = DEFAULT",
        [token_hash, user_id],
    )
    connection.execute(
        "UPDATE known_devices SET forgotten = true WHERE user_id = %(user)s AND token_hash IN ("
        "SELECT token_hash FROM known_devices WHERE user_id = %(user)s AND NOT forgotten "
        "ORDER BY login_number DESC OFFSET %(limit)s)",
        {"user": user_id, "limit": MAX_PER_USER},
    )
    return token


def forget_all(connection: psycopg.Connection, user_id: int) -> None:
    connection.execute("UPDATE known_devices SET forgotten = true WHERE user_id = %s", [user_id])


def delete_expired(connection: psycopg.Connection) -> None:
    """Delete what is no longer needed.

    A forgotten row must stay as long as the token is valid for another user of the browser. When
    it is valid for nobody, `remember` never takes it again.
    """
    with connection.transaction():
        sessions.lock(connection)  # a login at this moment can make the token valid again
        connection.execute(
            "DELETE FROM known_devices AS one "
            "WHERE NOT forgotten AND last_login_at <= statement_timestamp() - %(age)s "
            "OR forgotten AND NOT EXISTS ("
            "SELECT FROM known_devices WHERE token_hash = one.token_hash "
            "AND NOT forgotten AND last_login_at > statement_timestamp() - %(age)s)",
            {"age": MAX_AGE},
        )


def _may_keep(connection: psycopg.Connection, user_id: int, token: str) -> bool:
    """Return whether the token is from us, and was not forgotten for this user.

    Nobody else may choose a token.
    """
    (is_ours, was_forgotten) = connection.execute(
        "SELECT coalesce(bool_or("
        "NOT forgotten AND last_login_at > statement_timestamp() - %s), false), "
        "coalesce(bool_or(forgotten AND user_id = %s), false) "
        "FROM known_devices WHERE token_hash = %s",
        [MAX_AGE, user_id, hash_of(token)],
    ).fetchone()
    return is_ours and not was_forgotten
