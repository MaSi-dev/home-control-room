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
    Collector,
    Receiver,
    Source,
    SourceCheck,
    print_line,
    run,
)
from home_control_room.collectors.govee.config import ConfigError, SensorConfig, load_sensors
from home_control_room.collectors.govee.simulator import SIMULATED_SENSORS, simulated_source
from home_control_room.collectors.publisher import Publisher
from home_control_room.mqtt import (
    GOVEE_REJECTED_TOPIC,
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
        "--check-config",
        action="store_true",
        help="only check the config file, then end",
    )
    parser.add_argument(
        "--simulate",
        action="store_true",
        help="use invented data for three rooms; needs no Bluetooth and no config file",
    )
    parser.add_argument(
        "--simulate-attack",
        action="store_true",
        help="like --simulate, but somebody imitates the sensor of the bedroom",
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
    options.simulate |= options.simulate_attack
    if options.check_config and options.simulate:
        parser.error("--check-config does not work with a simulation, which needs no config file")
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
    if options.check_config:
        try:
            sensors = load_sensors(options.config)
        except ConfigError as error:
            logger.error("%s", error)
            return 2
        logger.info("the config file is valid. Number of sensors: %d", len(sensors))
        return 0

    try:
        broker = load_broker_settings(os.environ)
    except SettingsError as error:
        logger.error("MQTT settings: %s", error)
        return 2

    if options.simulate:
        interval = options.interval or REPORT_INTERVAL
        logger.info("simulating %d sensors, first output in %g s", len(SIMULATED_SENSORS), interval)
        source = simulated_source
        if options.simulate_attack:
            source = functools.partial(simulated_source, attack=True)
        asyncio.run(_run(SIMULATED_SENSORS, source, broker, report_interval=interval))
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
    try:
        asyncio.run(_run(sensors, bluetooth_source, broker))
    except BluetoothError as error:
        logger.error("Bluetooth is not available: %s", error)
        return 1
    return 0


async def _run(
    sensors: Sequence[SensorConfig],
    source: Source,
    broker: BrokerSettings | None,
    **options: float,
) -> None:
    """Run the collector. With a broker, send each printed line there as well."""
    if broker is None:
        await run(Collector(sensors, **options), source)
        return

    publisher = Publisher(broker, GOVEE_TOPIC)

    def output(line: str) -> None:
        print_line(line)
        publisher.publish(line)

    def send_rejection(line: str) -> bool:
        # During an outage, the collector keeps only the latest one for each room. So these
        # messages never take the place of waiting readings.
        if not publisher.connected:
            return False
        publisher.publish(line, GOVEE_REJECTED_TOPIC)
        return True

    @asynccontextmanager
    async def source_and_publisher(receiver: Receiver) -> AsyncIterator[SourceCheck]:
        # The source stops first, then the publisher sends what is left.
        async with publisher, source(receiver) as check_source:

            def check() -> None:
                check_source()
                publisher.check()

            yield check

    collector = Collector(sensors, output=output, send_rejection=send_rejection, **options)
    await run(collector, source_and_publisher)
