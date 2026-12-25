"""Load and check the collector settings."""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from home_control_room.mqtt import MAX_ROOM_LENGTH, names_a_device

# Shorter endings could match a neighbour's sensor by accident.
MIN_NAME_LENGTH = 4
# Reserved for examples. No real device has such an address.
EXAMPLE_ADDRESSES = "00:00:5E:00:53:"


class ConfigError(Exception):
    """The config file is missing or invalid."""


@dataclass(frozen=True, slots=True)
class SensorConfig:
    """One sensor. Its name and address stay out of every text made from this object."""

    name_ending: str = field(repr=False)
    address: str = field(repr=False)  # in capital letters
    room: str


class _EntryError(yaml.MarkedYAMLError):
    """An entry that is valid YAML, but not allowed here."""


class _StrictLoader(yaml.SafeLoader):
    """A safe loader that rejects repeated keys. PyYAML would silently keep only the last."""

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict:
        seen = set()
        for key, _ in node.value:
            if key.tag == "tag:yaml.org,2002:merge":
                raise _EntryError(
                    problem="the YAML shortcut << is not supported", problem_mark=key.start_mark
                )
            if not isinstance(key, yaml.ScalarNode):
                raise _EntryError(
                    problem="only plain text is allowed before the colon",
                    problem_mark=key.start_mark,
                )
            if key.value in seen:
                raise _EntryError(problem="this entry is listed twice", problem_mark=key.start_mark)
            seen.add(key.value)
        return super().construct_mapping(node, deep)


def load_sensors(path: Path) -> list[SensorConfig]:
    """Return the configured sensors.

    Error messages never contain sensor names or addresses, because people share such output.
    """
    try:
        document = yaml.load(
            path.read_text(encoding="utf-8"),
            Loader=_StrictLoader,  # noqa: S506 - this is a SafeLoader
        )
    except FileNotFoundError:
        raise ConfigError(
            f"{path} not found. Create it with: install -m 600 config.example.yaml {path}, "
            "or use --simulate."
        ) from None
    except OSError as error:
        raise ConfigError(f"cannot read {path}: {error.strerror}") from None
    except UnicodeDecodeError:
        raise ConfigError(f"{path} is not a UTF-8 text file. Save it as UTF-8.") from None
    except _EntryError as error:
        raise ConfigError(f"{path}{_position(error)}: {error.problem}") from None
    except yaml.YAMLError as error:
        # PyYAML's own message quotes the file, which contains sensor names and addresses.
        raise ConfigError(f"{path} is not valid YAML{_position(error)}") from None
    except Exception as error:
        # PyYAML lets errors of explicit types such as !!int through. They quote the value.
        raise ConfigError(
            f"{path} contains a value that cannot be read ({type(error).__name__}). "
            "Write everything as plain text, as in config.example.yaml."
        ) from None

    govee = document.get("govee") if isinstance(document, Mapping) else None
    sensors = govee.get("sensors") if isinstance(govee, Mapping) else None
    if not isinstance(sensors, Mapping) or not sensors:
        raise ConfigError(f"{path} needs at least one sensor under govee > sensors")
    return _check_sensors(sensors)


def _position(error: yaml.YAMLError) -> str:
    mark = getattr(error, "problem_mark", None)
    return f", line {mark.line + 1}" if mark else ""


def _check_sensors(sensors: Mapping[object, object]) -> list[SensorConfig]:
    checked = [
        _check_sensor(f"sensor {number} in the list", name, entry)
        for number, (name, entry) in enumerate(sensors.items(), start=1)
    ]
    # Before any message that contains a room.
    for number, sensor in enumerate(checked, start=1):
        room = sensor.room.casefold()
        # The last characters are enough to recognise a sensor.
        if any(other.name_ending[-MIN_NAME_LENGTH:].casefold() in room for other in checked):
            raise ConfigError(_wrong_room(f"sensor {number} in the list"))
    for number, sensor in enumerate(checked):
        for other in checked[:number]:
            if sensor.room == other.room:
                raise ConfigError(f"room {sensor.room!r} is used more than once")
            rooms = f"rooms {other.room!r} and {sensor.room!r}"
            if sensor.name_ending.endswith(other.name_ending) or other.name_ending.endswith(
                sensor.name_ending
            ):
                raise ConfigError(f"the names for {rooms} match the same sensor")
            if sensor.address == other.address:
                raise ConfigError(f"the addresses for {rooms} are the same")
    return checked


def _check_sensor(which: str, name: object, entry: object) -> SensorConfig:
    if not isinstance(name, str):
        raise ConfigError(f"{which}: put its name in quotes")
    if len(name) < MIN_NAME_LENGTH or name != name.strip():
        raise ConfigError(
            f"{which}: its name needs at least {MIN_NAME_LENGTH} characters and no spaces around it"
        )
    if not isinstance(entry, Mapping):
        # Before the protection against imitated sensors, there was only the room here.
        raise ConfigError(
            f"{which} has no Bluetooth address. Each sensor now needs a room and an address, "
            "as in config.example.yaml. The README explains how to find the address."
        )
    if not entry.keys() <= {"room", "address"}:
        raise ConfigError(f"{which}: only room and address are allowed")
    return SensorConfig(
        name, _check_address(which, entry.get("address")), _check_room(which, entry.get("room"))
    )


def _wrong_room(which: str) -> str:
    return (
        f"{which}: its room contains an address or the name of a sensor. These must stay private, "
        "but the room appears in the output and in the database. Enter a name such as bedroom."
    )


def _check_room(which: str, room: object) -> str:
    if not isinstance(room, str) or not room.strip():
        raise ConfigError(f"{which} needs a room name")
    if not room.isprintable():
        raise ConfigError(f"{which}: its room name contains a line break or control character")
    if len(room) > MAX_ROOM_LENGTH:
        raise ConfigError(f"{which}: its room name is longer than {MAX_ROOM_LENGTH} characters")
    if names_a_device(room):
        raise ConfigError(_wrong_room(which))
    return room


def _check_address(which: str, address: object) -> str:
    if address is None:
        raise ConfigError(f"{which} needs an address. The README explains how to find it.")
    if not isinstance(address, str):  # YAML reads some addresses as numbers
        raise ConfigError(f"{which}: put its address in quotes")
    address = address.upper()
    if not re.fullmatch(r"[0-9A-F]{2}(:[0-9A-F]{2}){5}", address):
        raise ConfigError(f"{which}: its address must look like {EXAMPLE_ADDRESSES}01")
    if address.startswith(EXAMPLE_ADDRESSES):
        raise ConfigError(
            f"{which} still has the address of an example. Enter its real address. "
            "The README explains how to find it."
        )
    return address
