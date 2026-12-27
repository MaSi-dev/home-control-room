"""Command line of the Bosch collector. In normal use, only deploy/server.sh calls it."""

import argparse
import asyncio
import json
import logging
import os
import signal
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

from home_control_room.collectors.bosch import dialog, pairing
from home_control_room.collectors.bosch.client import Client
from home_control_room.collectors.bosch.collector import Follower, run
from home_control_room.collectors.bosch.settings import FOLDER, Settings, client_files, load
from home_control_room.collectors.publisher import Publisher
from home_control_room.mqtt import (
    BOSCH_TOPIC,
    BrokerSettings,
    SettingsError,
    load_broker_settings,
)

logger = logging.getLogger(__name__)


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m home_control_room.collectors.bosch",
        description="Read the thermostats of a Bosch Smart Home Controller. It never changes them.",
    )
    action = parser.add_mutually_exclusive_group()
    action.add_argument(
        "--pair", action="store_true", help="introduce this program to the controller"
    )
    action.add_argument("--check", action="store_true", help="only check the settings, then end")
    action.add_argument(
        "--simulate", action="store_true", help="use an invented controller with three rooms"
    )
    options = parser.parse_args(arguments)
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("home_control_room").setLevel(logging.INFO)
    try:
        if options.pair:
            dialog.pair(FOLDER, _known_rooms())
            return 0
        broker = load_broker_settings(os.environ)
        if broker is None:
            raise SettingsError("HCR_MQTT_HOST is missing")
        if options.simulate:
            return _simulate(broker)
        settings = load(FOLDER)
        if not settings.rooms:
            raise SettingsError("no room was chosen yet. Run: deploy/server.sh pair-bosch")
        client = Client(settings, client_files(FOLDER, settings.client))
        if options.check:
            return 0
        return asyncio.run(_collect(client, settings, broker))
    except dialog.Cancelled as error:
        print(f"\n{error}.", file=sys.stderr)
        return 1
    except SettingsError as error:
        logger.error("%s", error)
        return 2


def _known_rooms() -> list[str]:
    """The rooms in the database. deploy/server.sh reads them, because we have no access to it."""
    return json.loads(os.environ.get("HCR_ROOMS") or "[]")


async def _collect(client: Client, settings: Settings, broker: BrokerSettings) -> int:
    stop = asyncio.Event()
    for number in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(number, stop.set)
    follower = Follower(client, settings.rooms)
    was_stopped = await run(follower, Publisher(broker, BOSCH_TOPIC), stop)
    return 0 if was_stopped else 1


def _simulate(broker: BrokerSettings) -> int:
    """Pair with the simulator and collect from it, all in this program."""
    from home_control_room.collectors.bosch import simulator

    with tempfile.TemporaryDirectory() as name:
        folder = Path(name)
        certificates = simulator.create_certificates(folder / "controller")
        with simulator.Simulator(certificates) as controller:
            address = "127.0.0.1"
            root = certificates.root
            client = pairing.create_client(folder)
            files = client_files(folder, client)
            found = pairing.find_controller(address, files, port=controller.pairing_port, root=root)
            pairing.register(
                address,
                files,
                controller_id=found,
                password=simulator.PASSWORD,
                port=controller.pairing_port,
                root=root,
            )
            rooms = {
                room.identifier: dialog.TRANSLATIONS[room.name.casefold()]
                for room in controller.rooms
            }
            settings = Settings(address, found, client, rooms)
            logger.info("simulating %d rooms", len(rooms))
            return asyncio.run(
                _collect(Client(settings, files, port=controller.port, root=root), settings, broker)
            )
