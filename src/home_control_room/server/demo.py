"""Fill the database of the demo with an invented history, its tickets and two invented users.

This must never touch a real installation. So it needs a setting that only compose.demo.yaml
has, and a database that is empty or that it filled itself.
"""

import logging
import math
import os
import random
import sys
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import psycopg
from psycopg import sql

from home_control_room.collectors.govee.simulator import SimulatedSensor, simulated_sensors
from home_control_room.mqtt import SettingsError, read_secret
from home_control_room.server import accounts, audit, humidity_check
from home_control_room.server.database import SCHEMA, connection_options
from home_control_room.server.passwords import Passwords

DAYS = 30
HOUR = 60  # minutes
DAY = 24 * HOUR
MARK = "demo.created"  # the entry in the audit log that marks a database as a demo

# The simulator starts with the typical values of each room. So the history comes back to them
# in its last hours, and nobody sees where the live readings begin.
CALM = 3 * HOUR
# How fast a room returns to its normal values in one minute, as in the simulator.
TEMPERATURE_RETURN = 1 - math.exp(-0.06)
HUMIDITY_RETURN = 1 - math.exp(-0.24)
SHOWER_HUMIDITY = 85.0
# The last shower, in minutes before now. It is long enough for a ticket. Afterwards the humidity
# stays between the two limits, so the ticket is still open when someone looks at the demo.
LAST_SHOWER = (70, 30)
# How much drier the room with the shower was before. So the older tickets were closed.
DRIER = 5.0

# Times without readings, in minutes before now.
GAPS = {
    "bedroom": [(9 * HOUR, 7 * HOUR)],
    "living_room": [(4 * DAY, 3 * DAY + 14 * HOUR)],
    "bathroom": [(17 * DAY, 15 * DAY + 6 * HOUR), (20 * HOUR, 19 * HOUR + 20)],
}

Row = tuple[datetime, float, float, int, int]

logger = logging.getLogger(__name__)


class NotADemo(Exception):
    """The database may belong to a real installation."""


def history(sensor: SimulatedSensor, now: datetime) -> Iterator[Row]:
    """Return one reading per minute. The same time always gives the same values."""
    rng = random.Random(sensor.room)  # noqa: S311 - not used for security
    end = now.replace(second=0, microsecond=0)
    temperature, humidity = sensor.typical_temperature, sensor.typical_humidity
    weather = 0.0  # moves slowly over days
    next_shower = shower_left = 0
    for ago in range(DAYS * DAY, 0, -1):
        time = end - timedelta(minutes=ago)
        minute = time.hour * HOUR + time.minute
        if sensor.has_shower and minute in (5 * HOUR, 18 * HOUR) and rng.random() < 0.8:
            next_shower = ago - rng.randrange(3 * HOUR)
        if ago == next_shower and ago > CALM:
            shower_left = rng.randint(8, 40)
        if sensor.has_shower and ago == LAST_SHOWER[0]:
            shower_left = LAST_SHOWER[0] - LAST_SHOWER[1]
        weather += rng.gauss(0, 0.02) - weather / (2 * DAY)
        strength = min(ago / CALM, 1.0)
        warmth = strength * (0.9 * math.sin((minute / DAY - 0.375) * math.tau) + weather)
        humidity_goal = sensor.typical_humidity - 3 * warmth
        if sensor.has_shower:
            humidity_goal -= DRIER * strength
        if shower_left:
            shower_left -= 1
            humidity_goal = SHOWER_HUMIDITY
        temperature += TEMPERATURE_RETURN * (sensor.typical_temperature + warmth - temperature)
        temperature += rng.gauss(0, 0.05)
        humidity += HUMIDITY_RETURN * (humidity_goal - humidity) + rng.gauss(0, 0.25)
        rssi = round(rng.gauss(sensor.typical_rssi, 3))
        if any(start >= ago > stop for start, stop in GAPS[sensor.room]):
            continue
        yield (
            time,
            round(temperature, 1),
            round(min(max(humidity, 0.0), 99.9), 1),
            sensor.battery,
            rssi,
        )


def is_demo(connection: psycopg.Connection) -> bool:
    """Return whether a database belongs to a demo."""
    return connection.execute(
        sql.SQL("SELECT EXISTS (SELECT FROM {} WHERE action = %s)").format(
            sql.Identifier(SCHEMA, "audit_log")
        ),
        [MARK],
    ).fetchone()[0]


def fill(connection: psycopg.Connection, logins: dict[str, str], *, now: datetime) -> bool:
    """Create everything in one transaction. Return False if it is already there.

    `logins` contains the hashed passwords of the two users.
    """
    with connection.transaction():
        if is_demo(connection):
            return False
        (is_used,) = connection.execute(
            "SELECT EXISTS (SELECT FROM rooms) OR EXISTS (SELECT FROM users)"
        ).fetchone()
        if is_used:
            raise NotADemo("the database already contains data that is not from the demo")
        audit.record(connection, MARK, actor=None)
        for username, name, role in (("alex", "Alex", "admin"), ("sam", "Sam", "resident")):
            accounts.add(
                connection,
                None,
                username=username,
                display_name=name,
                role=role,
                password_hash=logins[username],
                must_change_password=False,
            )
        for sensor in simulated_sensors():
            (room,) = connection.execute(
                # Unlike in a real installation, the readings from before create tickets too.
                "INSERT INTO rooms (name, humidity_checked_until, had_sensor) "
                "VALUES (%s, %s, true) RETURNING id",
                [sensor.room, now - timedelta(days=DAYS + 1)],
            ).fetchone()
            with (
                connection.cursor() as cursor,
                cursor.copy(
                    "COPY readings (room_id, measured_at, temperature, humidity, battery, rssi) "
                    "FROM STDIN"
                ) as copy,
            ):
                for row in history(sensor, now):
                    copy.write_row((room, *row))
    return True


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if os.environ.get("HCR_DEMO") != "yes":
        logger.error("this works only in the demo. Use: deploy/server.sh demo")
        return 2
    try:
        with Passwords().slot() as hasher:
            logins = {
                "alex": hasher.hash(read_secret(os.environ, "HCR_DEMO_ADMIN_PASSWORD_FILE")),
                "sam": hasher.hash(read_secret(os.environ, "HCR_DEMO_RESIDENT_PASSWORD_FILE")),
            }
        with psycopg.connect(**connection_options(os.environ)) as connection:
            created = fill(connection, logins, now=datetime.now(UTC))
            # The same check as in the worker opens and closes the tickets. The worker would do
            # this too, but maybe only after someone has already looked at the demo.
            humidity_check.check_all(connection)
    except (NotADemo, SettingsError, psycopg.Error) as error:
        logger.error("%s", error)
        return 1
    logger.info("created %s", f"{DAYS} invented days" if created else "nothing, it is all there")
    return 0


if __name__ == "__main__":
    sys.exit(main())
