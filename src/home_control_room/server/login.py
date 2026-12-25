"""Log in, log out and change the own password.

No database connection is held while a password is checked, because that takes long and there
are only a few connections.
"""

import psycopg
from psycopg_pool import ConnectionPool

from home_control_room.server import accounts, audit, login_limit, sessions
from home_control_room.server.accounts import User
from home_control_room.server.errors import Refused
from home_control_room.server.passwords import Passwords


def log_in(
    pool: ConnectionPool,
    passwords: Passwords,
    *,
    username: str,
    password: str,
    address: str,
    old_token: str | None,
) -> tuple[User, str]:
    """Return the user and the token of a new session."""
    user = _check_password(pool, passwords, username=username, password=password, address=address)
    with pool.connection() as connection, connection.transaction():
        if not accounts.is_unchanged(connection, user):
            raise _wrong_login()
        connection.execute("UPDATE users SET last_login_at = now() WHERE id = %s", [user.id])
        if old_token:
            sessions.end(connection, old_token)
        token = sessions.create(connection, user.id)
        audit.record(connection, "login.succeeded", actor=user.id, target=user.target)
        return accounts.get(connection, user.id), token


def log_out(connection: psycopg.Connection, user: User, token: str) -> None:
    with connection.transaction():
        sessions.end(connection, token)
        audit.record(connection, "logout", actor=user.id, target=user.target)


def change_password(
    pool: ConnectionPool,
    passwords: Passwords,
    user: User,
    *,
    current_password: str,
    new_password: str,
    address: str,
) -> tuple[User, str]:
    """End all sessions of the user. Return the user and the token of a new session."""
    user = _check_password(
        pool, passwords, username=user.username, password=current_password, address=address
    )
    with passwords.slot() as hasher:
        password_hash = hasher.hash(new_password)
    with pool.connection() as connection, connection.transaction():
        if not accounts.set_own_password(connection, user, password_hash):
            raise _wrong_login()
        token = sessions.create(connection, user.id)
        return accounts.get(connection, user.id), token


def _check_password(
    pool: ConnectionPool, passwords: Passwords, *, username: str, password: str, address: str
) -> User:
    """Return the user, or refuse the password.

    Unknown and inactive users take the same way as a wrong password, so that the time of the
    answer says nothing about them.
    """
    username = username.lower()
    # Wait first and count after that: so at most two attempts that may still turn out to be
    # right are counted at any time.
    with passwords.slot() as hasher:
        with pool.connection() as connection:
            attempt = login_limit.count(connection, username=username, address=address)
            user = accounts.find(connection, accounts.normal_username(username) or "")
        correct = hasher.verify(password, user.password_hash if user else None)
        new_hash = None
        if correct and hasher.is_outdated(user.password_hash):
            new_hash = hasher.hash(password)

    with pool.connection() as connection, connection.transaction():
        if correct and user.active:
            login_limit.forget(connection, attempt)
            if new_hash:
                connection.execute(
                    "UPDATE users SET password_hash = %s WHERE id = %s AND password_hash = %s",
                    [new_hash, user.id, user.password_hash],
                )
            return user
        audit.record(
            connection,
            "login.failed",
            actor=None,
            target=user.target if user else None,
            details={"username": user.username} if user else {},
        )
    raise _wrong_login()


def _wrong_login() -> Refused:
    return Refused("wrong_login", "The user name or the password is wrong.")
