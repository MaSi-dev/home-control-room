"""Command line of the Govee collector."""

import argparse
import asyncio
import copy
import functools
import logging
import os
import sys
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path

from home_control_room.collectors.govee.collector import (
    REPORT_INTERVAL,
    AdvertisementHandler,
    Collector,
    Source,
    SourceCheck,
    print_line,
    run,
)
from home_control_room.collectors.govee.config import ConfigError, load_sensors
from home_control_room.collectors.govee.simulator import SIMULATED_ROOMS, simulated_source
from home_control_room.collectors.publisher import Publisher
from home_control_room.mqtt import (
    GOVEE_TOPIC,
    BrokerSettings,
    SettingsError,
    load_broker_settings,
)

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
        "--interval",
        type=int,
        choices=range(2, 61),
        metavar="SECONDS",
        help="only with --simulate: report every 2 to 60 seconds (default: 60)",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="also log how many new advertisements each room received",
    )
    options = parser.parse_args(arguments)
    if options.interval and not options.simulate:
        parser.error("--interval works only with --simulate")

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
        return _collect(options)
    except KeyboardInterrupt:
        return 0


def _collect(options: argparse.Namespace) -> int:
    try:
        broker = load_broker_settings(os.environ)
    except SettingsError as error:
        logger.error("MQTT settings: %s", error)
        return 2

    if options.simulate:
        interval = options.interval or REPORT_INTERVAL
        logger.info("simulating %d sensors, first output in %g s", len(SIMULATED_ROOMS), interval)
        asyncio.run(_run(SIMULATED_ROOMS, simulated_source, broker, report_interval=interval))
        return 0

    try:
        sensors = load_sensors(options.config)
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
        asyncio.run(_run(sensors, source, broker))
    except BluetoothError as error:
        logger.error("Bluetooth is not available: %s", error)
        return 1
    return 0


async def _run(
    sensors: dict[str, str], source: Source, broker: BrokerSettings | None, **options: float
) -> None:
    """Run the collector. With a broker, send each printed line there as well."""
    if broker is None:
        await run(Collector(sensors, **options), source)
        return

    publisher = Publisher(broker, GOVEE_TOPIC)

    def output(line: str) -> None:
        print_line(line)
        publisher.publish(line)

    @asynccontextmanager
    async def source_and_publisher(handler: AdvertisementHandler) -> AsyncIterator[SourceCheck]:
        # The source stops first, then the publisher sends what is left.
        async with publisher, source(handler) as check_source:

            def check() -> None:
                check_source()
                publisher.check()

            yield check

    await run(Collector(sensors, output=output, **options), source_and_publisher)
