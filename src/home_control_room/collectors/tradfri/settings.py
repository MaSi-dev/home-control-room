"""The private files of the pairing. They stay on the Pi, outside of the repository.

    settings.json   address of the gateway, our name there, and the lights
    NAME.key        the key for this name. Whoever has it can control the lights

settings.json is written last and replaced in one step. It names the other file, so both always
belong together.
"""

import contextlib
import ipaddress
import json
import os
import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path

from home_control_room.mqtt import SettingsError, problem_with_room

FOLDER = Path("/run/ikea")  # in the container
FILE = "settings.json"
PREFIX = "hcr-"
PAIR_AGAIN = "Run: deploy/server.sh pair-ikea"

_IDENTITY = re.compile(re.escape(PREFIX) + "[0-9a-f]{16}")
# The gateway chooses the key. Real ones are said to have 16 letters and digits.
_KEY = re.compile(r"[!-~]{8,64}")


@dataclass(frozen=True, slots=True)
class ChosenLight:
    """Our own names for a light. Only these may appear in a message."""

    room: str
    name: str


@dataclass(frozen=True, slots=True)
class Settings:
    address: str = field(repr=False)
    identity: str = field(repr=False)  # our name in the gateway; it is random
    lights: Mapping[int, ChosenLight] = field(repr=False)  # by their number in the gateway


def is_home_address(text: str) -> bool:
    """Whether this can be the address of a device in the home network."""
    try:
        address = ipaddress.IPv4Address(text)
    except ValueError:
        return False
    return (
        address.is_private
        and not address.is_loopback
        and not address.is_link_local
        and not address.is_unspecified
        and not address.is_reserved
    )


def is_key(text: object) -> bool:
    return isinstance(text, str) and _KEY.fullmatch(text) is not None


def load(folder: Path) -> Settings:
    """Read and check settings.json. Messages never quote it, because people share messages."""
    path = folder / FILE
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        lights = {int(n): ChosenLight(**light) for n, light in document.pop("lights").items()}
        settings = Settings(**document, lights=lights)
        is_valid = _is_valid(settings)
    except FileNotFoundError:
        raise SettingsError(f"there is no pairing. {PAIR_AGAIN}") from None
    except OSError as error:
        raise SettingsError(f"cannot read {path}: {error.strerror}") from None
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        is_valid = False
    if not is_valid:
        raise SettingsError(f"{path} is not valid. {PAIR_AGAIN}")
    return settings


def _is_valid(settings: Settings) -> bool:
    lights = settings.lights.values()
    return (
        isinstance(settings.address, str)
        and is_home_address(settings.address)
        and _IDENTITY.fullmatch(settings.identity) is not None
        and all(problem_with_room(text) is None for x in lights for text in (x.room, x.name))
        and len(set(lights)) == len(lights)
        and all(number >= 0 for number in settings.lights)
    )


def load_key(folder: Path, identity: str) -> str:
    path = _key_file(folder, identity)
    try:
        key = path.read_text(encoding="ascii")
    except OSError as error:
        raise SettingsError(f"cannot read the key: {error.strerror}. {PAIR_AGAIN}") from None
    except ValueError:
        key = None
    if not is_key(key):
        raise SettingsError(f"the key is not valid. {PAIR_AGAIN}")
    return key


def save_key(folder: Path, identity: str, key: str) -> None:
    _write(_key_file(folder, identity), key)


def save(folder: Path, settings: Settings) -> None:
    """Replace the settings. Then delete the keys of older pairings."""
    new = folder / f"{FILE}.new"
    new.unlink(missing_ok=True)
    _write(new, json.dumps(asdict(settings), ensure_ascii=False, indent=2))
    new.replace(folder / FILE)
    delete_other_keys(folder, settings.identity)


def delete_other_keys(folder: Path, identity: str | None) -> None:
    """Delete every key but the one of this identity."""
    for file in folder.glob(f"{PREFIX}*.key"):
        if identity is None or file != _key_file(folder, identity):
            with contextlib.suppress(FileNotFoundError):
                file.unlink()


def _key_file(folder: Path, identity: str) -> Path:
    return folder / f"{identity}.key"


def _write(path: Path, content: str) -> None:
    """Create a file. From the start, only the owner can read it, and nobody can change it."""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
    with open(descriptor, "w", encoding="utf-8") as file:
        file.write(content)
        file.flush()
        os.fsync(file.fileno())
