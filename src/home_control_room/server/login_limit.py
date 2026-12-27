"""Limit failed logins, counted in the database.

Each attempt is counted before the password is checked, and removed again if it was right. So
many requests at the same time cannot get more tries than one after the other.
"""

import hashlib
import ipaddress
from datetime import timedelta

import psycopg

from home_control_room.server.errors import Refused

WINDOW = timedelta(minutes=15)
PER_USERNAME_AND_ADDRESS = 5
PER_ADDRESS = 20
PER_USERNAME = 50

# Any fixed number, different from the other locks. Two attempts are never counted at once.
LOCK = 4_872_116

# A limit of 5 is reached if there is a fifth attempt, counted from the newest one. The next
# try is possible when that one no longer counts.
_BLOCKED_FOR = """
    SELECT ceil(extract(epoch FROM max(attempted_at) + %(window)s - clock_timestamp()))::integer
    FROM (
        (SELECT attempted_at FROM login_attempts
         WHERE username_hash = %(username)s AND address = %(address)s
         ORDER BY attempted_at DESC OFFSET %(both)s - 1 LIMIT 1)
        UNION ALL
        (SELECT attempted_at FROM login_attempts WHERE address = %(address)s
         ORDER BY attempted_at DESC OFFSET %(per_address)s - 1 LIMIT 1)
        UNION ALL
        (SELECT attempted_at FROM login_attempts WHERE username_hash = %(username)s
         ORDER BY attempted_at DESC OFFSET %(per_username)s - 1 LIMIT 1)
    ) AS limits
    WHERE attempted_at > clock_timestamp() - %(window)s
"""


def count(connection: psycopg.Connection, *, username: str, address: str) -> int:
    """Count an attempt and return its ID, or refuse it if there were too many."""
    parameters = {
        "username": hashlib.sha256(username.encode()).digest(),
        "address": _normal(address),
        "window": WINDOW,
        "both": PER_USERNAME_AND_ADDRESS,
        "per_address": PER_ADDRESS,
        "per_username": PER_USERNAME,
    }
    with connection.transaction():
        connection.execute("SELECT pg_advisory_xact_lock(%s)", [LOCK])
        # Attempts from the future exist after the clock was set back. They would block all
        # logins until that time comes again. This is after the lock, so all others are older.
        connection.execute("DELETE FROM login_attempts WHERE attempted_at > clock_timestamp()")
        (seconds,) = connection.execute(_BLOCKED_FOR, parameters).fetchone()
        if seconds is not None:
            raise Refused(
                "too_many_attempts", "Too many failed logins.", retry_after=max(seconds, 1)
            )
        (identifier,) = connection.execute(
            "INSERT INTO login_attempts (attempted_at, address, username_hash) "
            "VALUES (clock_timestamp(), %(address)s, %(username)s) RETURNING id",
            parameters,
        ).fetchone()
    return identifier


def forget(connection: psycopg.Connection, attempt: int) -> None:
    """The password was right, so the attempt does not count."""
    connection.execute("DELETE FROM login_attempts WHERE id = %s", [attempt])


def delete_old(connection: psycopg.Connection) -> None:
    connection.execute(
        "DELETE FROM login_attempts WHERE attempted_at <= clock_timestamp() - %s "
        "OR attempted_at > clock_timestamp()",
        [WINDOW],
    )


def _normal(address: str) -> str:
    """Return one form for each address. Clients without a known address share one counter.

    A home gets at least 2^64 addresses of IPv6, and each device can use many of them. So they
    count as one.
    """
    try:
        parsed = ipaddress.ip_address(address.partition("%")[0])
    except ValueError:
        return "0.0.0.0"  # noqa: S104 - not used to listen
    if parsed.version == 4:
        return str(parsed)
    if parsed.ipv4_mapped:
        return str(parsed.ipv4_mapped)
    return str(ipaddress.ip_network((parsed, 64), strict=False))
