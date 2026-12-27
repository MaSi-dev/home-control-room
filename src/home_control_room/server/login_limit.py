"""Limit failed logins, counted in the database.

Each attempt is counted before the password is checked, and removed again if it was right. So
many requests at the same time cannot get more tries than one after the other.

A device that the user has logged in with before has its own counter. Everyone else shares the
other three, which never count or block a known device.
"""

import hashlib
import ipaddress
from collections.abc import Hashable, Mapping
from dataclasses import dataclass
from datetime import timedelta

import psycopg

from home_control_room.server.errors import Refused

WINDOW = timedelta(minutes=15)
PER_KNOWN_DEVICE = 10
PER_USERNAME_AND_ADDRESS = 5
PER_ADDRESS = 20
PER_USERNAME = 50

# How many requests may check a password or wait for it. All of them together have 14 places, see
# `passwords`. So some are always left for known devices, also if many addresses attack. An address
# has enough for a family that logs in at the same moment.
PLACES_PER_KNOWN_DEVICE = 2  # and 2 for changing the password in it
PLACES_PER_ADDRESS = 6
PLACES_FOR_UNKNOWN_DEVICES = 10

# Any fixed number, different from the other locks. Two attempts are never counted at once.
LOCK = 4_872_116

# A limit of 5 is reached if there is a fifth attempt, counted from the newest one. The next
# try is possible when that one no longer counts. Attempts from the future exist after the clock
# was set back. They do not count, or they would block until that time comes again.
_BLOCKED_FOR = """
    WITH recent AS NOT MATERIALIZED (
        SELECT * FROM login_attempts
        WHERE attempted_at > statement_timestamp() - %(window)s
        AND attempted_at <= statement_timestamp()
    ), others AS NOT MATERIALIZED (
        SELECT * FROM recent WHERE device_hash IS NULL AND %(device)s::bytea IS NULL
    )
    SELECT ceil(extract(epoch FROM max(attempted_at) + %(window)s - statement_timestamp()))::integer
    FROM (
        (SELECT attempted_at FROM recent
         WHERE username_hash = %(username)s AND device_hash = %(device)s
         ORDER BY attempted_at DESC OFFSET %(per_device)s - 1 LIMIT 1)
        UNION ALL
        (SELECT attempted_at FROM others
         WHERE username_hash = %(username)s AND address = %(address)s
         ORDER BY attempted_at DESC OFFSET %(both)s - 1 LIMIT 1)
        UNION ALL
        (SELECT attempted_at FROM others WHERE address = %(address)s
         ORDER BY attempted_at DESC OFFSET %(per_address)s - 1 LIMIT 1)
        UNION ALL
        (SELECT attempted_at FROM others WHERE username_hash = %(username)s
         ORDER BY attempted_at DESC OFFSET %(per_username)s - 1 LIMIT 1)
    ) AS limits
"""


@dataclass(frozen=True, slots=True)
class Client:
    """Who tries to log in, and as whom."""

    username: str
    address: str
    device: bytes | None = None  # only if it is known for this user name, see `known_devices`

    def places(self) -> Mapping[Hashable, int]:
        """Return the limits for `Passwords.slot`."""
        if self.device is not None:
            return {self.device: PLACES_PER_KNOWN_DEVICE}
        return {
            _normal(self.address): PLACES_PER_ADDRESS,
            "unknown devices": PLACES_FOR_UNKNOWN_DEVICES,
        }


def check(connection: psycopg.Connection, client: Client) -> None:
    """Refuse an attempt if there were too many. `count` decides, but this costs less."""
    _check(connection, _parameters(client))


def count(connection: psycopg.Connection, client: Client) -> int:
    """Count an attempt and return its ID, or refuse it if there were too many."""
    parameters = _parameters(client)
    with connection.transaction():
        connection.execute("SELECT pg_advisory_xact_lock(%s)", [LOCK])
        _check(connection, parameters)
        (identifier,) = connection.execute(
            "INSERT INTO login_attempts (attempted_at, address, username_hash, device_hash) "
            "VALUES (clock_timestamp(), %(address)s, %(username)s, %(device)s) RETURNING id",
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


def _parameters(client: Client) -> dict[str, object]:
    return {
        "username": hashlib.sha256(client.username.encode()).digest(),
        "address": _normal(client.address),
        "device": client.device,
        "window": WINDOW,
        "per_device": PER_KNOWN_DEVICE,
        "both": PER_USERNAME_AND_ADDRESS,
        "per_address": PER_ADDRESS,
        "per_username": PER_USERNAME,
    }


def _check(connection: psycopg.Connection, parameters: Mapping[str, object]) -> None:
    (seconds,) = connection.execute(_BLOCKED_FOR, parameters).fetchone()
    if seconds is not None:
        raise Refused("too_many_attempts", "Too many failed logins.", retry_after=max(seconds, 1))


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
