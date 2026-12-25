"""Command line of the Govee collector."""

import argparse
import asyncio
import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from home_control_room.collectors.govee.collector import REPORT_INTERVAL, Collector, run
from home_control_room.collectors.govee.config import ConfigError, load_sensors
from home_control_room.collectors.govee.simulator import SIMULATED_ROOMS, simulated_source

logger = logging.getLogger(__name__)


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="govee-collector",
        description="Print readings from Govee H5075 sensors as JSON lines.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("config.local.yaml"),
        help="config file with your sensors (default: %(default)s)",
    )
    parser.add_argument(
        "--simulate",
        action="store_true",
        help="use invented data for three rooms; needs no Bluetooth and no config file",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="also log how many new advertisements each room received",
    )
    options = parser.parse_args(arguments)

    # Readings go to stdout, all messages to stderr.
    logging.basicConfig(
        stream=sys.stderr, level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s"
    )
    # Only our own messages get more detailed.
    logging.getLogger("home_control_room").setLevel(
        logging.DEBUG if options.debug else logging.INFO
    )

    try:
        return _collect(options.config, options.simulate)
    except KeyboardInterrupt:
        return 0


def _collect(config: Path, simulate: bool) -> int:
    if simulate:
        logger.info(
            "simulating %d sensors, first output in %g s", len(SIMULATED_ROOMS), REPORT_INTERVAL
        )
        asyncio.run(run(Collector(SIMULATED_ROOMS), simulated_source))
        return 0

    try:
        sensors = load_sensors(config)
    except ConfigError as error:
        logger.error("%s", error)
        return 2

    # Imported here so that the simulation does not need a Bluetooth stack.
    from home_control_room.collectors.govee.bluetooth import BluetoothError, bluetooth_source

    # bleak's detailed logs contain names and addresses. This must come after the import:
    # bleak turns them on while it loads if the environment variable BLEAK_LOGGING is set.
    logging.getLogger("bleak").setLevel(logging.WARNING)

    logger.info("listening for %d sensors, first output in %g s", len(sensors), REPORT_INTERVAL)
    try:
        asyncio.run(run(Collector(sensors), bluetooth_source))
    except BluetoothError as error:
        logger.error("Bluetooth is not available: %s", error)
        return 1
    return 0
