"""Load and check the collector settings."""

from collections.abc import Mapping
from pathlib import Path

import yaml

from home_control_room.mqtt import MAX_ROOM_LENGTH

# Shorter endings could match a neighbour's sensor by accident.
MIN_NAME_LENGTH = 4


class ConfigError(Exception):
    """The config file is missing or invalid."""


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


def load_sensors(path: Path) -> dict[str, str]:
    """Return the configured sensors as {end of the Bluetooth name: room}.

    Error messages never contain sensor names, because people share such output.
    """
    try:
        document = yaml.load(
            path.read_text(encoding="utf-8"),
            Loader=_StrictLoader,  # noqa: S506 - this is a SafeLoader
        )
    except FileNotFoundError:
        raise ConfigError(
            f"{path} not found. Copy config.example.yaml to {path}, or use --simulate."
        ) from None
    except OSError as error:
        raise ConfigError(f"cannot read {path}: {error.strerror}") from None
    except UnicodeDecodeError:
        raise ConfigError(f"{path} is not a UTF-8 text file. Save it as UTF-8.") from None
    except _EntryError as error:
        raise ConfigError(f"{path}{_position(error)}: {error.problem}") from None
    except yaml.YAMLError as error:
        # PyYAML's own message quotes the file, which contains sensor names.
        raise ConfigError(f"{path} is not valid YAML{_position(error)}") from None
    except Exception as error:
        # PyYAML lets errors of explicit types such as !!int through. They quote the value.
        raise ConfigError(
            f"{path} contains a value that cannot be read ({type(error).__name__}). "
            "Write names and rooms as plain text, as in config.example.yaml."
        ) from None

    govee = document.get("govee") if isinstance(document, Mapping) else None
    sensors = govee.get("sensors") if isinstance(govee, Mapping) else None
    if not isinstance(sensors, Mapping) or not sensors:
        raise ConfigError(f"{path} needs at least one sensor under govee > sensors")
    return _check_sensors(sensors)


def _position(error: yaml.YAMLError) -> str:
    mark = getattr(error, "problem_mark", None)
    return f", line {mark.line + 1}" if mark else ""


def _check_sensors(sensors: Mapping[object, object]) -> dict[str, str]:
    checked: dict[str, str] = {}
    for number, (name, room) in enumerate(sensors.items(), start=1):
        if not isinstance(name, str):
            raise ConfigError(f"sensor {number} in the list: put its name in quotes")
        if len(name) < MIN_NAME_LENGTH or name != name.strip():
            raise ConfigError(
                f"sensor {number} in the list: its name needs at least {MIN_NAME_LENGTH} "
                "characters and no spaces around it"
            )
        if not isinstance(room, str) or not room.strip():
            raise ConfigError(f"sensor {number} in the list needs a room name")
        if not room.isprintable():
            raise ConfigError(f"room {room!r} contains a line break or control character")
        if len(room) > MAX_ROOM_LENGTH:
            raise ConfigError(
                f"the room name of sensor {number} in the list is longer than "
                f"{MAX_ROOM_LENGTH} characters"
            )
        if room in checked.values():
            raise ConfigError(f"room {room!r} is used more than once")
        for other, other_room in checked.items():
            if name.endswith(other) or other.endswith(name):
                raise ConfigError(
                    f"the names for rooms {other_room!r} and {room!r} match the same sensor"
                )
        checked[name] = room
    return checked
