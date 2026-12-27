"""Log in, log out and change the own password.

No database connection is held while a password is checked, because that takes long and there
are only a few connections.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

import psycopg
from psycopg_pool import ConnectionPool

from home_control_room.server import accounts, audit, known_devices, login_limit, sessions
from home_control_room.server.errors import Refused, invalid_fields
from home_control_room.server.passwords import Hasher, Passwords
from home_control_room.server.sessions import Login
from home_control_room.server.user import User


@dataclass(frozen=True, slots=True)
class NewLogin(Login):
    device_token: str = field(repr=False)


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
    device_token: str | None,
) -> NewLogin:
    """Create a new session. `end_session` must come before, also if this fails."""
    with (
        _check(
            pool,
            passwords,
            username=username,
            password=password,
            address=address,
            device_token=device_token,
        ) as (_, attempt),
        pool.connection() as connection,
        connection.transaction(),
    ):
        if _finish(connection, attempt):
            user = attempt.user
            connection.execute(
                "UPDATE users SET last_login_at = statement_timestamp() WHERE id = %s", [user.id]
            )
            token = sessions.create(connection, user.id)
            audit.record(connection, "login.succeeded", actor=user.id, target=user.target)
            return NewLogin(
                accounts.get(connection, user.id),
                token,
                known_devices.remember(connection, user.id, device_token),
            )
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
) -> NewLogin:
    """End all sessions of the user, and create a new one. Only this browser stays known."""
    with _check(
        pool,
        passwords,
        username=login.user.username,
        password=current_password,
        address=address,
        session_token=login.token,
    ) as (hasher, attempt):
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
                        return NewLogin(
                            accounts.get(connection, user.id),
                            sessions.create(connection, user.id),
                            # A new token, because somebody could have a copy of the old one.
                            known_devices.remember(connection, user.id, None),
                        )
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


@contextmanager
def _check(
    pool: ConnectionPool,
    passwords: Passwords,
    *,
    username: str,
    password: str,
    address: str,
    device_token: str | None = None,
    session_token: str | None = None,
) -> Iterator[tuple[Hasher, _Attempt]]:
    """Count an attempt and check the password. `_finish` must follow inside of this.

    Unknown and inactive users take the same way as a wrong password, and unknown devices the same
    as known ones, so that the time of the answer says nothing about them.
    """
    username = username.lower()

    def find(connection: psycopg.Connection) -> tuple[User | None, login_limit.Client]:
        user = accounts.find(connection, accounts.normal_username(username) or "")
        if session_token:
            # Logged in, so nobody else may block it. Always this counter: with the one of the
            # cookie, a browser would get new tries by deleting the cookie.
            device = sessions.hash_of(session_token)
        else:
            device = known_devices.find(connection, device_token, user.id if user else None)
        return user, login_limit.Client(username, address, device)

    with pool.connection() as connection:
        _, client = find(connection)
        login_limit.check(connection, client)  # a blocked attempt takes nobody's place
    # Wait first and count after that. So at most two attempts that may still turn out to be
    # right are counted at any time.
    with passwords.slot(client.places()) as hasher:
        with pool.connection() as connection:
            user, client = find(connection)  # again, because waiting can take a while
            attempt = login_limit.count(connection, client)
        is_right = hasher.verify(password, user.password_hash if user else None)
        new_hash = None
        if is_right and hasher.is_outdated(user.password_hash):
            new_hash = hasher.hash(password)
        yield hasher, _Attempt(attempt, user, is_right, new_hash)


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
