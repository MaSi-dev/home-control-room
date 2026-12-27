"""Log in, log out and change the own password.

No database connection is held while a password is checked, because that takes long and there
are only a few connections.
"""

from dataclasses import dataclass

import psycopg
from psycopg_pool import ConnectionPool

from home_control_room.server import accounts, audit, login_limit, sessions
from home_control_room.server.errors import Refused, invalid_fields
from home_control_room.server.passwords import Hasher, Passwords
from home_control_room.server.sessions import Login
from home_control_room.server.user import User


def end_session(pool: ConnectionPool, token: str) -> None:
    """End the session that a browser has, if it is still valid, before someone logs in there."""
    with pool.connection() as connection, connection.transaction():
        sessions.lock(connection)
        user = sessions.find(connection, token)
        sessions.end(connection, token)
        if user:
            audit.record(connection, "logout", actor=user.id, target=user.target)


def log_in(
    pool: ConnectionPool,
    passwords: Passwords,
    *,
    username: str,
    password: str,
    address: str,
) -> Login:
    """Create a new session. `end_session` must come before, also if this fails."""
    # Wait first and count after that. So at most two attempts that may still turn out to be
    # right are counted at any time.
    with passwords.slot() as hasher:
        attempt = _check(pool, hasher, username=username, password=password, address=address)
        with pool.connection() as connection, connection.transaction():
            if _finish(connection, attempt):
                user = attempt.user
                connection.execute(
                    "UPDATE users SET last_login_at = statement_timestamp() WHERE id = %s",
                    [user.id],
                )
                token = sessions.create(connection, user.id)
                audit.record(connection, "login.succeeded", actor=user.id, target=user.target)
                return Login(accounts.get(connection, user.id), token)
    raise _wrong_login()


def log_out(connection: psycopg.Connection, login: Login) -> None:
    with sessions.change_by(connection, login) as user:
        sessions.end(connection, login.token)
        audit.record(connection, "logout", actor=user.id, target=user.target)


def change_password(
    pool: ConnectionPool,
    passwords: Passwords,
    login: Login,
    *,
    current_password: str,
    new_password: str,
    address: str,
) -> Login:
    """End all sessions of the user, and create a new one."""
    with passwords.slot() as hasher:
        attempt = _check(
            pool,
            hasher,
            username=login.user.username,
            password=current_password,
            address=address,
        )
        new_hash = None
        if attempt.is_right and new_password != current_password:
            new_hash = hasher.hash(new_password)
        with pool.connection() as connection, connection.transaction():
            # Refused only after the transaction, because the attempt must be saved in any case.
            if not _finish(connection, attempt):
                problem = _wrong_login()
            elif new_hash is None:
                # Otherwise a temporary password that others know could stay.
                problem = invalid_fields(
                    "The new password is the same as the old one.", ["new_password"]
                )
            else:
                try:
                    own = [("users", login.user.id)]
                    with sessions.change_by(connection, login, rows=own) as user:
                        accounts.set_own_password(connection, user, new_hash)
                        token = sessions.create(connection, user.id)
                        return Login(accounts.get(connection, user.id), token)
                except Refused as error:
                    problem = error
    raise problem


@dataclass(frozen=True, slots=True)
class _Attempt:
    """A password was checked, but its user can have changed in the meantime."""

    id: int  # in the table of failed logins
    user: User | None
    is_right: bool
    new_hash: str | None  # if the stored one was made with old parameters


def _check(
    pool: ConnectionPool, hasher: Hasher, *, username: str, password: str, address: str
) -> _Attempt:
    """Count an attempt and check the password. `_finish` must follow.

    Unknown and inactive users take the same way as a wrong password, so that the time of the
    answer says nothing about them.
    """
    username = username.lower()
    with pool.connection() as connection:
        attempt = login_limit.count(connection, username=username, address=address)
        user = accounts.find(connection, accounts.normal_username(username) or "")
    is_right = hasher.verify(password, user.password_hash if user else None)
    new_hash = None
    if is_right and hasher.is_outdated(user.password_hash):
        new_hash = hasher.hash(password)
    return _Attempt(attempt, user, is_right, new_hash)


def _finish(connection: psycopg.Connection, attempt: _Attempt) -> bool:
    """Return whether the password is right, and still is. Otherwise it is a failed login."""
    sessions.lock(connection)
    user = attempt.user
    if attempt.is_right and accounts.is_unchanged(connection, user):
        login_limit.forget(connection, attempt.id)
        if attempt.new_hash:
            connection.execute(
                "UPDATE users SET password_hash = %s WHERE id = %s", [attempt.new_hash, user.id]
            )
        return True
    audit.record(
        connection,
        "login.failed",
        actor=None,
        target=user.target if user else None,
        details={"username": user.username} if user else {},
    )
    return False


def _wrong_login() -> Refused:
    return Refused("wrong_login", "The user name or the password is wrong.")
