"""The questions and answers of `deploy/server.sh pair-bosch`. A person must sit at the terminal."""

import getpass
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path

from home_control_room.collectors.bosch import pairing
from home_control_room.collectors.bosch.client import DEVICES, PORT, ROOMS, Client
from home_control_room.collectors.bosch.collector import TARGET
from home_control_room.collectors.bosch.connection import (
    ROOT,
    CertificateError,
    ClientFiles,
    ControllerError,
    RequestRefused,
)
from home_control_room.collectors.bosch.settings import (
    Settings,
    client_files,
    is_home_address,
    load,
    save,
)
from home_control_room.mqtt import SettingsError, problem_with_room

PASSWORD_ATTEMPTS = 3
READ_ATTEMPTS = 5  # the controller needs a moment until it knows a new client
READ_PAUSE = 2.0  # seconds

# Usual German names of rooms, and the names that our web app translates.
TRANSLATIONS = {
    "arbeitszimmer": "office",
    "bad": "bathroom",
    "badezimmer": "bathroom",
    "büro": "office",
    "diele": "hall",
    "esszimmer": "dining_room",
    "flur": "hallway",
    "gästezimmer": "guest_room",
    "kinderzimmer": "childrens_room",
    "küche": "kitchen",
    "schlafzimmer": "bedroom",
    "waschküche": "laundry_room",
    "wohnzimmer": "living_room",
}


class Cancelled(Exception):
    """The user, or a failed check, has ended the dialog. The text says what to do next."""


def pair(
    folder: Path,
    known_rooms: Sequence[str],
    *,
    pairing_port: int = pairing.PORT,
    port: int = PORT,
    root: Path = ROOT,
) -> None:
    """Ask for everything and save it. Only the simulator has other ports and another authority."""
    try:
        old = load(folder)
    except SettingsError:
        old = None
    client = None  # a new one
    try:
        if old and _agrees("There is already a pairing. Keep it, and only choose the rooms again?"):
            new = replace(old, address=_ask_address(old.address))
        else:
            address = _ask_address(old.address if old else None)
            client = pairing.create_client(folder)
            files = client_files(folder, client)
            controller_id = _find_controller(address, files, pairing_port, root)
            _register(address, files, controller_id, pairing_port, root)
            # Now the controller knows us. If something fails later, this must not be lost. But the
            # old choice of rooms is not saved again: after a reset, the controller can give their
            # numbers to other rooms.
            new = Settings(address, controller_id, client, {})
            save(folder, new)
            print("The controller has accepted us.")
            if old:  # its key is deleted here, but a stolen copy would still work
                print("It still knows our old name. Remove it in the Bosch app, under")
                print(f"Management > Mobile devices: {old.client}")
        rooms = _read_rooms(Client(new, client_files(folder, new.client), port=port, root=root))
        if old:  # these names also count if no values have arrived yet
            known_rooms = [*old.rooms.values(), *known_rooms]
        new = replace(new, rooms=_choose_rooms(rooms, new.rooms, list(dict.fromkeys(known_rooms))))
        save(folder, new)
    except (EOFError, KeyboardInterrupt):
        raise Cancelled("cancelled. You can run this command again at any time") from None
    finally:
        _delete_unused_key(folder, client)
    print("\nSaved. The key and the settings stay on this computer, in a private folder.")


def _delete_unused_key(folder: Path, client: str | None) -> None:
    if client is None:
        return
    try:
        is_used = load(folder).client == client
    except SettingsError:
        is_used = False
    if not is_used:
        files = client_files(folder, client)
        files.key.unlink(missing_ok=True)
        files.certificate.unlink(missing_ok=True)


def _ask_address(old: str | None) -> str:
    print("\nThe Bosch app shows the IP address of the controller, and so does your router.")
    question = "IP address of the controller" + (f" [{old}]: " if old else ": ")
    while True:
        address = input(question).strip() or old or ""
        if is_home_address(address):
            return address
        print("This is not an IPv4 address in a home network. Four numbers with dots are needed.")


def _find_controller(address: str, files: ClientFiles, port: int, root: Path) -> str:
    """Wait for the button. Check the controller before anything secret is sent."""
    while True:
        _ask_for_the_button()
        try:
            controller_id = pairing.find_controller(address, files, port=port, root=root)
            break
        except CertificateError as error:
            raise _wrong_controller(error) from None
        except ControllerError as error:
            print(f"No connection: {error}. Check the address, and press the button again.")
    print("\nThe certificate comes from Bosch. It belongs to the controller with this ID:")
    print(f"\n    {controller_id}\n")
    print("Compare it with the label on your controller (often called MAC). Upper and lower case")
    print("and the separators do not matter. If it is different, somebody may be in between.")
    if not _agrees("Is it the same?", default=False):
        raise Cancelled("this is not your controller. Nothing was sent")
    return controller_id


def _ask_for_the_button() -> None:
    print("\nNow press the button on the controller:")
    print("  - Controller II: press it briefly.")
    print("  - First controller: hold it until its lights flash.")
    input("Then press Enter here at once: ")


def _wrong_controller(error: CertificateError) -> Cancelled:
    return Cancelled(f"stopped, because this may be a wrong controller: {error}. Nothing was sent")


def _register(address: str, files: ClientFiles, controller_id: str, port: int, root: Path) -> None:
    attempts = PASSWORD_ATTEMPTS
    password = None
    while True:
        if password is None:
            print("\nThe system password is the one that you have chosen in the Bosch app. It is")
            print("used once and not saved. You cannot see it while you type.")
            password = getpass.getpass("System password of the controller: ")
        try:
            pairing.register(
                address, files, controller_id=controller_id, password=password, port=port, root=root
            )
            return
        except pairing.WrongPassword:
            attempts -= 1
            if not attempts:
                raise Cancelled("the password was wrong too often") from None
            print("The controller did not accept this password. Try again.")
            password = None
        except CertificateError as error:
            raise _wrong_controller(error) from None
        except RequestRefused as error:
            raise Cancelled(f"the controller refused the pairing: {error}") from None
        except ControllerError as error:
            print(f"No connection: {error}. The time after the button may be over.")
            _ask_for_the_button()


def _read_rooms(client: Client) -> dict[str, str]:
    """Return the ID and the name of each room with heating."""
    print("\nReading the rooms ...")
    try:
        for attempt in range(1, READ_ATTEMPTS + 1):
            try:
                rooms, devices = client.read(ROOMS), client.read(DEVICES)
                break
            except ControllerError as error:
                if attempt == READ_ATTEMPTS:
                    raise Cancelled(
                        f"cannot read the rooms: {error}. Run this command again to choose them"
                    ) from None
                time.sleep(READ_PAUSE)
    finally:
        client.close()
    heated = {
        str(device.get("roomId"))
        for device in devices
        if isinstance(services := device.get("deviceServiceIds"), list) and TARGET in services
    }
    found = {
        room["id"]: _printable(room.get("name"))
        for room in rooms
        if isinstance(room.get("id"), str) and room["id"] in heated
    }
    if not found:
        raise Cancelled("the controller has no room with a thermostat")
    return found


def _printable(name: object) -> str:
    """Remove what could change the terminal."""
    text = "".join(c for c in name if c.isprintable()).strip() if isinstance(name, str) else ""
    return text or "room without a name"


def _choose_rooms(
    rooms: Mapping[str, str], old: Mapping[str, str], known: Sequence[str]
) -> dict[str, str]:
    print("\nChoose a name for each room. Use the same name as for the humidity sensor in this")
    print("room, so that the web app shows both together.")
    if known:
        print(f"Rooms until now: {', '.join(known)}")
    print("Enter takes the name in brackets. A minus sign (-) leaves the room out.")
    while True:
        chosen: dict[str, str] = {}
        for room, bosch_name in rooms.items():
            suggestion = old.get(room) or _suggestion(bosch_name, known)
            if suggestion in chosen.values():
                suggestion = None
            name = _ask_room(bosch_name, suggestion, set(chosen.values()))
            if name is not None:
                chosen[room] = name
        if chosen:
            return chosen
        print("Choose at least one room.")


def _ask_room(bosch_name: str, suggestion: str | None, taken: set[str]) -> str | None:
    question = f"  {bosch_name}" + (f" [{suggestion}]: " if suggestion else ": ")
    while True:
        name = input(question).strip() or suggestion or ""
        if name == "-":
            return None
        problem = "you have already used it" if name in taken else problem_with_room(name)
        if problem is None:
            return name
        print(f"  This name is not possible: {problem}.")


def _suggestion(bosch_name: str, known: Sequence[str]) -> str | None:
    """Return a room that we know already, or a name in the same style."""
    name = _simple(bosch_name)
    translated = TRANSLATIONS.get(name, name)
    for candidate in (name, translated):
        for room in known:
            if _simple(room) == candidate:
                return room
    return translated if problem_with_room(translated) is None else None


def _simple(name: str) -> str:
    """Return the name in the style of the names in our settings."""
    return re.sub(r"[\W_]+", "_", name.casefold()).strip("_")


def _agrees(question: str, *, default: bool = True) -> bool:
    while True:
        answer = input(f"{question} [{'Y/n' if default else 'y/N'}]: ").strip().casefold()
        if answer in ("", "y", "yes", "n", "no"):
            return default if not answer else answer.startswith("y")
