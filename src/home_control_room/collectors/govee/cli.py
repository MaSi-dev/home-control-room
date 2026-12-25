"""Command line of the Govee collector."""

import argparse
import asyncio
import copy
import functools
import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from home_control_room.collectors.govee.collector import REPORT_INTERVAL, Collector, run
from home_control_room.collectors.govee.config import ConfigError, load_sensors
from home_control_room.collectors.govee.simulator import SIMULATED_ROOMS, simulated_source

logger = logging.getLogger(__name__)


class _HideLibraryDetails(logging.Filter):
    """Replace messages of libraries, because they may contain sensor names or addresses."""

    def filter(self, record: logging.LogRecord) -> logging.LogRecord:
        if record.name.partition(".")[0] == "home_control_room":
            return record
        error = f" ({record.exc_info[0].__name__})" if record.exc_info else ""
        safe = copy.copy(record)
        safe.msg = (
            f"problem reported by {record.name}, line {record.lineno}{error}. If readings stop, "
            "restart the collector. Details are hidden because they may contain sensor names."
        )
        safe.args = safe.exc_info = safe.exc_text = safe.stack_info = None
        return safe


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
    log = logging.StreamHandler(sys.stderr)
    log.addFilter(_HideLibraryDetails())
    logging.basicConfig(
        handlers=[log], level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s"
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
    # Without bleak's own handlers, its warnings go through our filter.
    logging.getLogger("bleak").setLevel(logging.WARNING)
    logging.getLogger("bleak").handlers.clear()

    logger.info("listening for %d sensors, first output in %g s", len(sensors), REPORT_INTERVAL)
    source = functools.partial(bluetooth_source, name_endings=tuple(sensors))
    try:
        asyncio.run(run(Collector(sensors), source))
    except BluetoothError as error:
        logger.error("Bluetooth is not available: %s", error)
        return 1
    return 0
