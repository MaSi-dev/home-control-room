"""Run the real command in its own process with replayed BlueZ signals.

Usage: python replay_cli.py CONFIG [ARGUMENTS...]
"""

import asyncio
import contextlib
import sys

from bluez_replay import ReplayManager, install, manufacturer_data

from home_control_room.collectors.govee import cli
from home_control_room.collectors.govee.collector import Collector, run


class SendingManager(ReplayManager):
    async def active_scan(self, *arguments):
        stop = await super().active_scan(*arguments)
        self.add_device()
        for _ in range(3):
            self.change(ManufacturerData=manufacturer_data())
        return stop


async def short_run(collector, source):
    with contextlib.suppress(TimeoutError):
        async with asyncio.timeout(0.3):
            await run(collector, source, tick_interval=0.01)


def prepare_and_run(config, *arguments):
    # Load the Bluetooth module only when the command does, as in real use.
    real_collect = cli._collect

    def collect(*options):
        install(SendingManager())
        return real_collect(*options)

    cli.Collector = lambda sensors: Collector(sensors, report_interval=0.1)
    cli.run = short_run
    cli._collect = collect
    return cli.main(["--config", config, *arguments])


if __name__ == "__main__":
    sys.exit(prepare_and_run(*sys.argv[1:]))
