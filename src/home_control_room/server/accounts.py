"""Users: create, change, and the rules about admins.

Each function that changes something is one transaction, together with its audit entry.
"""

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime

import psycopg
from psycopg.rows import class_row

from home_control_room.server import audit
from home_control_room.server.errors import Refused

MIN_USERNAME = 3
MAX_USERNAME = 32
MAX_DISPLAY_NAME = 60

# Any fixed number, different from the other locks. Changes of users wait for each other. So
# two admins cannot remove each other at the same time and leave nobody.
LOCK = 4_872_115

USER_COLUMNS = (
    "id, username, display_name, role, active, must_change_password, created_at, last_login_at, "
    "password_hash, password_changed_at"
)


@dataclass(frozen=True, slots=True)
class User:
    id: int
    username: str
    display_name: str
    role: str
    active: bool
    must_change_password: bool
    created_at: datetime
    last_login_at: datetime | None
    password_hash: str = field(repr=False)
    password_changed_at: datetime

    @property
    def target(self) -> str:
        """The name of this user in the audit log."""
        return f"user:{self.id}"


def normal_username(text: str) -> str | None:
    """Return the name in lower case, or None if no user can have it."""
    # Checked before `lower`, which turns some foreign characters into normal letters.
    if re.fullmatch(r"[A-Za-z0-9._-]+", text) is None:
        return None
    return text.lower() if MIN_USERNAME <= len(text) <= MAX_USERNAME else None


def is_readable(text: str) -> bool:
    """Return whether a name has no control characters or other invisible tricks."""
    joiners = "\u200c\u200d"  # needed by some languages and emojis
    return all(char in joiners or unicodedata.category(char)[0] not in "C" for char in text) and (
        "\u2028" not in text and "\u2029" not in text
    )


def find(connection: psycopg.Connection, username: str) -> User | None:
    return _select(connection, "username = %s", username)


def get(connection: psycopg.Connection, user_id: int) -> User:
    user = _select(connection, "id = %s", user_id)
    if user is None:
        raise Refused("not_found", "There is no such user.")
    return user


def all_users(connection: psycopg.Connection) -> list[User]:
    with connection.cursor(row_factory=class_row(User)) as cursor:
        return cursor.execute(f"SELECT {USER_COLUMNS} FROM users ORDER BY id").fetchall()  # noqa: S608


def has_active_admin(connection: psycopg.Connection, *, except_user: int = 0) -> bool:
    return (
        connection.execute(
            "SELECT FROM users WHERE active AND role = 'admin' AND id <> %s LIMIT 1", [except_user]
        ).fetchone()
        is not None
    )


def add(connection: psycopg.Connection, actor: int | None, **columns: object) -> User:
    """Create a user without any check of rights. The caller opens the transaction."""
    row = connection.execute(
        "INSERT INTO users (username, display_name, role, password_hash, must_change_password) "
        "VALUES (%(username)s, %(display_name)s, %(role)s, %(password_hash)s, "
        "%(must_change_password)s) ON CONFLICT DO NOTHING RETURNING id",
        columns,
    ).fetchone()
    if row is None:
        raise Refused("username_taken", "This user name is already taken.")
    user = get(connection, row[0])
    details = {"username": user.username, "role": user.role}
    audit.record(connection, "user.created", actor=actor, target=user.target, details=details)
    return user


def create_first_admin(
    connection: psycopg.Connection, *, username: str, display_name: str, password_hash: str
) -> User:
    """For the command line. Works only without an active admin."""
    with connection.transaction():
        _lock(connection)
        if has_active_admin(connection):
            raise Refused("conflict", "There is already an active admin.")
        return add(
            connection,
            None,
            username=username,
            display_name=display_name,
            role="admin",
            password_hash=password_hash,
            must_change_password=False,
        )


def create(
    connection: psycopg.Connection,
    actor: int,
    *,
    username: str,
    display_name: str,
    role: str,
    password_hash: str,
) -> User:
    """Create a user with a temporary password."""
    with connection.transaction():
        _lock_as_admin(connection, actor)
        return add(
            connection,
            actor,
            username=username,
            display_name=display_name,
            role=role,
            password_hash=password_hash,
            must_change_password=True,
        )


def change(
    connection: psycopg.Connection, actor: int, user_id: int, changes: Mapping[str, object]
) -> User:
    """Change `display_name`, `role` or `active`."""
    with connection.transaction():
        _lock_as_admin(connection, actor)
        user = get(connection, user_id)
        new = {
            name: changes.get(name, getattr(user, name))
            for name in ("display_name", "role", "active")
        }
        different = {
            name: [getattr(user, name), value]
            for name, value in new.items()
            if value != getattr(user, name)
        }
        if not different:
            return user
        stays_admin = new["active"] and new["role"] == "admin"
        if not stays_admin and not has_active_admin(connection, except_user=user_id):
            raise Refused("last_admin", "The last active admin cannot be changed.")
        connection.execute(
            "UPDATE users SET display_name = %(display_name)s, role = %(role)s, "
            "active = %(active)s WHERE id = %(id)s",
            {**new, "id": user_id},
        )
        if "role" in different or not new["active"]:
            end_sessions(connection, user_id)
        audit.record(
            connection,
            "user.changed",
            actor=actor,
            target=user.target,
            details={"username": user.username, "changes": different},
        )
        return get(connection, user_id)


def set_temporary_password(
    connection: psycopg.Connection, actor: int | None, user_id: int, password_hash: str
) -> None:
    """`actor` is an admin, or None for the command line."""
    with connection.transaction():
        if actor is not None:
            _lock_as_admin(connection, actor)
        user = get(connection, user_id)
        _set_password(connection, user_id, password_hash, must_change=True)
        audit.record(connection, "password.reset", actor=actor, target=user.target)


def set_own_password(connection: psycopg.Connection, user: User, password_hash: str) -> bool:
    """Return False if the password was changed by someone else in the meantime.

    The caller opens the transaction, because it also creates the new session.
    """
    if not is_unchanged(connection, user):
        return False
    _set_password(connection, user.id, password_hash, must_change=False)
    audit.record(connection, "password.changed", actor=user.id, target=user.target)
    return True


def is_unchanged(connection: psycopg.Connection, user: User) -> bool:
    """Return whether the user is still active and has the same password, and keep it so.

    Checking a password takes a while, and an admin can lock the user in this time.
    """
    return (
        connection.execute(
            "SELECT FROM users WHERE id = %s AND active AND password_changed_at = %s FOR UPDATE",
            [user.id, user.password_changed_at],
        ).fetchone()
        is not None
    )


def end_sessions(connection: psycopg.Connection, user_id: int) -> None:
    connection.execute("DELETE FROM sessions WHERE user_id = %s", [user_id])


def _set_password(
    connection: psycopg.Connection, user_id: int, password_hash: str, *, must_change: bool
) -> None:
    connection.execute(
        "UPDATE users SET password_hash = %s, password_changed_at = clock_timestamp(), "
        "must_change_password = %s WHERE id = %s",
        [password_hash, must_change, user_id],
    )
    end_sessions(connection, user_id)


def _select(connection: psycopg.Connection, condition: str, value: object) -> User | None:
    with connection.cursor(row_factory=class_row(User)) as cursor:
        return cursor.execute(
            f"SELECT {USER_COLUMNS} FROM users WHERE {condition}",  # noqa: S608
            [value],
        ).fetchone()


def _lock(connection: psycopg.Connection) -> None:
    connection.execute("SELECT pg_advisory_xact_lock(%s)", [LOCK])


def _lock_as_admin(connection: psycopg.Connection, actor: int) -> None:
    """Also check the actor again: another admin may have changed the role a moment ago."""
    _lock(connection)
    row = connection.execute(
        "SELECT FROM users WHERE id = %s AND active AND role = 'admin'", [actor]
    ).fetchone()
    if row is None:
        raise Refused("forbidden", "You are no longer an admin.")
