"""Command line of the IKEA collector. In normal use, only deploy/server.sh calls it."""

import argparse
import asyncio
import json
import logging
import os
import signal
import sys
from collections.abc import Mapping, Sequence

from home_control_room.collectors.publisher import Publisher
from home_control_room.collectors.tradfri import dialog, openssl, pairing
from home_control_room.collectors.tradfri.client import Client
from home_control_room.collectors.tradfri.collector import Collector, run
from home_control_room.collectors.tradfri.settings import (
    FOLDER,
    PAIR_AGAIN,
    ChosenLight,
    load,
    load_key,
)
from home_control_room.mqtt import (
    IKEA_TOPIC,
    BrokerSettings,
    SettingsError,
    load_broker_settings,
)

logger = logging.getLogger(__name__)


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m home_control_room.collectors.tradfri",
        description="Read the lights of an IKEA TRADFRI gateway. It never changes them.",
    )
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--pair", action="store_true", help="introduce this program to the gateway")
    action.add_argument("--check", action="store_true", help="only check the settings, then end")
    action.add_argument(
        "--simulate", action="store_true", help="use an invented gateway with some lights"
    )
    options = parser.parse_args(arguments)
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("home_control_room").setLevel(logging.INFO)
    try:
        openssl.load()  # tells at once if it is missing
        if options.pair:
            dialog.pair(FOLDER, _known_rooms())
            return 0
        broker = load_broker_settings(os.environ)
        if broker is None:
            raise SettingsError("HCR_MQTT_HOST is missing")
        if options.simulate:
            return _simulate(broker)
        settings = load(FOLDER)
        if not settings.lights:
            raise SettingsError(f"no light was chosen yet. {PAIR_AGAIN}")
        client = Client(settings.address, settings.identity, load_key(FOLDER, settings.identity))
        if options.check:
            return 0
        return asyncio.run(_collect(client, settings.lights, broker))
    except dialog.Cancelled as error:
        print(f"\n{error}.", file=sys.stderr)
        return 1
    except SettingsError as error:
        logger.error("%s", error)
        return 2


def _known_rooms() -> list[str]:
    """The rooms in the database. deploy/server.sh reads them, because we have no access to it."""
    return json.loads(os.environ.get("HCR_ROOMS") or "[]")


async def _collect(
    client: Client, lights: Mapping[int, ChosenLight], broker: BrokerSettings
) -> int:
    stop = asyncio.Event()
    for number in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(number, stop.set)
    publisher = Publisher(broker, IKEA_TOPIC)
    was_stopped = await run(Collector(client, lights, publisher.publish), publisher, stop)
    return 0 if was_stopped else 1


def _simulate(broker: BrokerSettings) -> int:
    """Pair with the simulator and collect from it, all in this program."""
    from home_control_room.collectors.tradfri import simulator

    with simulator.Simulator() as gateway:
        identity = pairing.create_identity()
        key = asyncio.run(
            pairing.register(gateway.address, simulator.SECURITY_CODE, identity, port=gateway.port)
        )
        client = Client(gateway.address, identity, key, port=gateway.port)
        logger.info("simulating %d lights", len(simulator.CHOSEN_LIGHTS))
        return asyncio.run(_collect(client, simulator.CHOSEN_LIGHTS, broker))
