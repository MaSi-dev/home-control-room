"""Load and check the collector settings."""

from collections.abc import Mapping
from pathlib import Path

import yaml

# Shorter endings could match a neighbour's sensor by accident.
MIN_NAME_LENGTH = 4


class ConfigError(Exception):
    """The config file is missing or invalid."""


def load_sensors(path: Path) -> dict[str, str]:
    """Return the configured sensors as {end of the Bluetooth name: room}."""
    try:
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(
            f"{path} not found. Copy config.example.yaml to {path}, or use --simulate."
        ) from None
    except (OSError, UnicodeDecodeError) as error:
        raise ConfigError(f"cannot read {path}: {error}") from error
    except yaml.YAMLError as error:
        raise ConfigError(f"{path} is not valid YAML: {error}") from error

    govee = document.get("govee") if isinstance(document, Mapping) else None
    sensors = govee.get("sensors") if isinstance(govee, Mapping) else None
    if not isinstance(sensors, Mapping) or not sensors:
        raise ConfigError(f"{path} needs at least one sensor under govee > sensors")
    return _check_sensors(sensors)


def _check_sensors(sensors: Mapping[object, object]) -> dict[str, str]:
    checked: dict[str, str] = {}
    for name, room in sensors.items():
        if not isinstance(name, str):
            raise ConfigError(f"put the sensor name {name!r} in quotes")
        if len(name) < MIN_NAME_LENGTH or name != name.strip():
            raise ConfigError(
                f"sensor name {name!r} needs at least {MIN_NAME_LENGTH} characters "
                "and no spaces around it"
            )
        if not isinstance(room, str) or not room.strip():
            raise ConfigError(f"sensor {name!r} needs a room name")
        if room in checked.values():
            raise ConfigError(f"room {room!r} is used more than once")
        for other in checked:
            if name.endswith(other) or other.endswith(name):
                raise ConfigError(f"sensor names {other!r} and {name!r} match the same sensor")
        checked[name] = room
    return checked
