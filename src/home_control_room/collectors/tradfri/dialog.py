"""The questions and answers of `deploy/server.sh pair-ikea`. A person must sit at the terminal."""

import asyncio
import getpass
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path

from home_control_room.collectors.pairing_dialog import (
    Cancelled,
    agrees,
    is_home_address,
    printable,
)
from home_control_room.collectors.tradfri import pairing
from home_control_room.collectors.tradfri.client import Client
from home_control_room.collectors.tradfri.dtls import GatewayError, KeyRefused
from home_control_room.collectors.tradfri.lights import NAME, is_light
from home_control_room.collectors.tradfri.session import PORT, USUAL_TIMES, Times
from home_control_room.collectors.tradfri.settings import (
    ChosenLight,
    Settings,
    delete_other_keys,
    load,
    load_key,
    save,
    save_key,
)
from home_control_room.mqtt import SettingsError, problem_with_room

CODE_ATTEMPTS = 3
NAME_ATTEMPTS = 3


def pair(
    folder: Path, known_rooms: Sequence[str], *, port: int = PORT, times: Times = USUAL_TIMES
) -> None:
    """Ask for everything and save it. Only the simulator has another port."""
    try:
        old = load(folder)
        load_key(folder, old.identity)
    except SettingsError:
        old = None
    try:
        if old and agrees("There is already a pairing. Keep it, and only choose the lights again?"):
            new = replace(old, address=_ask_address(old.address))
            before = old.lights
        else:
            address = _ask_address(old.address if old else None)
            identity, key = _register(address, port, times)
            # A gateway that was reset can give the numbers again, to other lights. So the choice
            # from before is only a suggestion. It is not saved until a person has confirmed it.
            before = old.lights if old and old.address == address else {}
            new = Settings(address, identity, {})
            save_key(folder, identity, key)
            # The gateway knows us now. If something fails later, this must not be lost.
            save(folder, new)
            print("The gateway has accepted us.")
        key = load_key(folder, new.identity)
        lights = _read_lights(Client(new.address, new.identity, key, port=port, times=times))
        if not new.lights and (before := _with_own_name(before, lights)):
            print(
                "\nThe suggestions are from the pairing before. Check each of them: after a reset"
            )
            print("of the gateway, a number can be another light.")
        new = replace(new, lights=_choose_lights(lights, before, known_rooms))
        save(folder, new)
    except (EOFError, KeyboardInterrupt):
        raise Cancelled("cancelled. You can run this command again at any time") from None
    finally:
        _delete_unused_keys(folder)
    print("\nSaved. The key and the settings stay on this computer, in a private folder.")


def _delete_unused_keys(folder: Path) -> None:
    try:
        identity = load(folder).identity
    except SettingsError:
        identity = None
    delete_other_keys(folder, identity)


def _ask_address(old: str | None) -> str:
    print("\nYour router shows the IP address of the gateway. Its name there often starts with GW.")
    question = "IP address of the gateway" + (f" [{old}]: " if old else ": ")
    while True:
        address = input(question).strip() or old or ""
        if is_home_address(address):
            return address
        print("This is not an IPv4 address in a home network. Four numbers with dots are needed.")


def _register(address: str, port: int, times: Times) -> tuple[str, str]:
    """Return our new name in the gateway, and the key for it."""
    print("\nThe security code is on the label under the gateway. It has 16 letters and digits.")
    print("It is used once and not saved. You cannot see it while you type.")
    print("Upper and lower case matter.")
    attempts = CODE_ATTEMPTS
    while True:
        code = getpass.getpass("Security code of the gateway: ").strip()
        if not pairing.is_security_code(code):
            print("The code must have 16 letters and digits, without spaces. Try again.")
            continue
        print("Asking the gateway. This can take half a minute ...")
        try:
            return _get_key(address, code, port, times)
        except KeyRefused:
            problem = "The gateway did not accept this code"
        except GatewayError as error:
            # A wrong address, or a gateway that is switched off or has no time for us.
            problem = f"No connection to the gateway: {error}"
        attempts -= 1
        if not attempts:
            raise Cancelled(
                f"{problem}. Check the address and the code, restart the gateway, and run this "
                "command again"
            )
        print(f"{problem}. Try again.")


def _get_key(address: str, code: str, port: int, times: Times) -> tuple[str, str]:
    for attempt in range(1, NAME_ATTEMPTS + 1):
        # A new name each time. If an answer got lost, the gateway knows a name whose key we do not
        # have, and it never tells a key twice.
        identity = pairing.create_identity()
        try:
            key = asyncio.run(pairing.register(address, code, identity, port=port, times=times))
            return identity, key
        except pairing.NameTaken:
            if attempt == NAME_ATTEMPTS:
                raise
    raise AssertionError


def _read_lights(client: Client) -> dict[int, str]:
    """Return the number and the name of each light."""
    print("\nReading the lights ...")

    async def read() -> dict[int, dict | None]:
        try:
            return {number: await client.device(number) for number in await client.device_ids()}
        finally:
            client.close()

    try:
        devices = asyncio.run(read())
    except KeyRefused:
        raise Cancelled(
            "the gateway no longer accepts our key. It forgets a key that was not used for about 6 "
            "weeks. Run this command again, and do not keep the old pairing"
        ) from None
    except GatewayError as error:
        raise Cancelled(
            f"cannot read the lights: {error}. Run this command again to choose them"
        ) from None
    lights = {
        n: printable(d.get(NAME), "light without a name")
        for n, d in devices.items()
        if d and is_light(d)
    }
    if not lights:
        raise Cancelled("the gateway has no lights")
    return lights


def _with_own_name(old: Mapping[int, ChosenLight], lights: Mapping[int, str]) -> dict:
    """Leave out lights that share their name in the IKEA app. After a reset, it proves nothing."""
    names = [light.ikea_name for light in old.values()]
    names_now = list(lights.values())
    return {
        number: light
        for number, light in old.items()
        if names.count(light.ikea_name) == 1 and names_now.count(light.ikea_name) <= 1
    }


def _choose_lights(
    lights: Mapping[int, str], old: Mapping[int, ChosenLight], known_rooms: Sequence[str]
) -> dict[int, ChosenLight]:
    print("\nChoose a room and a name for each light. Use the same names of rooms as for the other")
    print("sensors, so that the web app shows everything of a room together.")
    if known_rooms:
        print(f"Rooms until now: {', '.join(known_rooms)}")
    print("Enter takes the text in brackets. A minus sign (-) as the room leaves the light out.")
    if len(set(lights.values())) < len(lights):
        print("Some lights have the same name in the IKEA app. If you do not know which is which,")
        print("stop with Ctrl+C, rename one of them in the app for a moment, and run this again.")
    while True:
        chosen: dict[int, ChosenLight] = {}
        for number, ikea_name in lights.items():
            before = old.get(number)
            print(f"\n  {ikea_name} (number {number})")
            if before and before.ikea_name != ikea_name:
                print("    This number had another name in the IKEA app before. It was")
                print(f"    {before.name} in the room {before.room}. It may be another light now.")
                before = None  # so Enter cannot take it by mistake
            room = _ask_name("Room", before.room if before else None, taken=set())
            if room is None:
                continue
            taken = {light.name for light in chosen.values() if light.room == room}
            suggestion = before.name if before else ikea_name
            if suggestion in taken or problem_with_room(suggestion):
                suggestion = None
            name = _ask_name("Name", suggestion, taken)
            if name is not None:
                chosen[number] = ChosenLight(room, name, ikea_name)
        if chosen:
            return chosen
        print("\nChoose at least one light.")


def _ask_name(what: str, suggestion: str | None, taken: set[str]) -> str | None:
    question = f"    {what}" + (f" [{suggestion}]: " if suggestion else ": ")
    while True:
        name = input(question).strip() or suggestion or ""
        if name == "-":
            return None
        problem = (
            "this room already has a light with it" if name in taken else problem_with_room(name)
        )
        if problem is None:
            return name
        print(f"    This is not possible: {problem}.")
