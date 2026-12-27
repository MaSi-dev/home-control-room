"""What all MQTT programs share: topics and the connection settings.

MQTT is the message service between the collectors and the server. The program in the
middle that passes the messages on is called the broker.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from paho.mqtt.client import Client
from paho.mqtt.enums import CallbackAPIVersion

GOVEE_TOPIC = "hcr/readings/govee"
# Short notes about readings that were rejected because they may be false. A worker that does
# not know them yet skips them as invalid readings, so nothing gets lost.
REJECTED = "/rejected"
GOVEE_REJECTED_TOPIC = GOVEE_TOPIC + REJECTED
ALL_READINGS = "hcr/readings/#"
# What thermostats report. The rights of the broker are in deploy/mosquitto/acl.
HEATING = "hcr/heating/"
BOSCH_TOPIC = HEATING + "bosch"
ALL_HEATING = HEATING + "#"
# What lamps report.
LIGHTS = "hcr/lights/"
IKEA_TOPIC = LIGHTS + "ikea"
ALL_LIGHTS = LIGHTS + "#"

# The server rejects longer names, so the collector must not accept them either.
MAX_ROOM_LENGTH = 100
# °C, the lowest and the highest target of a thermostat. Bosch documents them. For other values, the
# collector sends that the target is not known.
TARGET_TEMPERATURES = (5, 30)

# Six pairs of hexadecimal digits, with any separators or none, or the name of a Govee sensor.
_DEVICE = re.compile(r"[0-9a-f]{2}([\W_]*[0-9a-f]{2}){5}|GVH[\W_]*\d", re.IGNORECASE)

PORT = 1883
KEEPALIVE = 30  # seconds; a connection without an answer for longer than this is lost
CONNECT_TIMEOUT = 5.0  # seconds


def names_a_device(room: str) -> bool:
    """Return whether a room contains a Bluetooth address or a sensor name, probably by mistake.

    Rooms appear in the output and are stored, but addresses and sensor names must stay private.
    """
    return _DEVICE.search(room) is not None


def problem_with_room(room: str) -> str | None:
    """Return why this cannot be the name of a room, or None. The text never quotes the name."""
    if not room.strip():
        return "it is empty"
    if not room.isprintable():
        return "it contains a line break or control character"
    if len(room) > MAX_ROOM_LENGTH:
        return f"it is longer than {MAX_ROOM_LENGTH} characters"
    if names_a_device(room):
        return "it contains an address or the name of a device"
    return None


class SettingsError(Exception):
    """An environment variable or secret file is missing or wrong."""


@dataclass(frozen=True, slots=True)
class BrokerSettings:
    address: str  # host name, or path of a Unix socket
    is_socket: bool
    username: str
    password: str = field(repr=False)


def load_broker_settings(environment: Mapping[str, str]) -> BrokerSettings | None:
    """Return the settings from the environment, or None if MQTT is not set up."""
    socket = environment.get("HCR_MQTT_SOCKET", "")
    host = environment.get("HCR_MQTT_HOST", "")
    if not socket and not host:
        return None
    if socket and host:
        raise SettingsError("set only one of HCR_MQTT_SOCKET and HCR_MQTT_HOST")
    username = environment.get("HCR_MQTT_USERNAME", "")
    if not username:
        raise SettingsError("HCR_MQTT_USERNAME is missing")
    password = read_secret(environment, "HCR_MQTT_PASSWORD_FILE")
    return BrokerSettings(socket or host, bool(socket), username, password)


def read_secret(environment: Mapping[str, str], variable: str) -> str:
    """Return the content of the file that the variable names."""
    path = environment.get(variable, "")
    if not path:
        raise SettingsError(f"{variable} is missing")
    try:
        secret = Path(path).read_text(encoding="utf-8").strip()
    except OSError as error:
        raise SettingsError(f"cannot read {path} ({variable}): {error.strerror}") from None
    except UnicodeDecodeError:
        raise SettingsError(f"{path} ({variable}) is not a text file") from None
    if not secret:
        raise SettingsError(f"{path} ({variable}) is empty")
    return secret


def create_client(
    settings: BrokerSettings, kind: type[Client] = Client, **options: object
) -> Client:
    """Return a client that connects with its method `reconnect`."""
    client = kind(
        CallbackAPIVersion.VERSION2,
        # The broker replaces this with the user name, so that no user can take over the
        # session of another one.
        client_id=settings.username,
        transport="unix" if settings.is_socket else "tcp",
        **options,
    )
    client.username_pw_set(settings.username, settings.password)
    client.connect_timeout = CONNECT_TIMEOUT
    client.connect_async(settings.address, PORT, KEEPALIVE)
    return client
