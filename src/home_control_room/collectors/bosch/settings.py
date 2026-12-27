"""The private files of the pairing. They stay on the Pi, outside of the repository.

    settings.json     address and ID of the controller, our name there, and the rooms
    oss_NAME.crt      our certificate
    oss_NAME.key      its key. Whoever has it can control the heating

settings.json is written last and replaced in one step. It names the other two files, so all three
always belong together.
"""

import contextlib
import ipaddress
import json
import os
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path

from home_control_room.collectors.bosch.connection import ClientFiles
from home_control_room.mqtt import SettingsError, problem_with_room

FOLDER = Path("/run/bosch")  # in the container
FILE = "settings.json"


@dataclass(frozen=True, slots=True)
class Settings:
    """Only the rooms of our own may appear in a message."""

    address: str = field(repr=False)
    controller_id: str = field(repr=False)
    client: str  # our name in the controller; it is random
    # The ID of a room in the controller, and its name here.
    rooms: Mapping[str, str] = field(repr=False)


def client_files(folder: Path, client: str) -> ClientFiles:
    return ClientFiles(folder / f"{client}.crt", folder / f"{client}.key")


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


def load(folder: Path) -> Settings:
    """Read and check settings.json. Messages never quote it, because people share messages."""
    path = folder / FILE
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        settings = Settings(**document)
    except FileNotFoundError:
        raise SettingsError("there is no pairing. Run: deploy/server.sh pair-bosch") from None
    except OSError as error:
        raise SettingsError(f"cannot read {path}: {error.strerror}") from None
    except (ValueError, TypeError):
        raise _broken(path) from None
    texts = (settings.address, settings.controller_id, settings.client)
    if not all(isinstance(text, str) for text in texts) or not isinstance(settings.rooms, dict):
        raise _broken(path)
    names = list(settings.rooms.values())
    if any(not isinstance(name, str) or problem_with_room(name) for name in names):
        raise _broken(path)
    if len(set(names)) != len(names) or not is_home_address(settings.address):
        raise _broken(path)
    return settings


def _broken(path: Path) -> SettingsError:
    return SettingsError(f"{path} is not valid. Run: deploy/server.sh pair-bosch")


def save(folder: Path, settings: Settings) -> None:
    """Replace the settings. Then delete the keys of older pairings."""
    new = folder / f"{FILE}.new"
    new.unlink(missing_ok=True)
    # From the start, only the owner can read it, and nobody can change it.
    descriptor = os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
    with open(descriptor, "w", encoding="utf-8") as file:
        json.dump(asdict(settings), file, ensure_ascii=False, indent=2)
        file.flush()
        os.fsync(file.fileno())
    new.replace(folder / FILE)
    delete_other_clients(folder, settings.client)


def delete_other_clients(folder: Path, client: str | None) -> None:
    """Delete the key and certificate of every client but this one."""
    kept = set() if client is None else {f"{client}.crt", f"{client}.key"}
    for file in folder.glob("oss_*"):
        if file.name not in kept:
            with contextlib.suppress(FileNotFoundError):
                file.unlink()
