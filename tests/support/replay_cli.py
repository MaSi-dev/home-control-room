"""Run the real command in its own process with replayed BlueZ signals.

Usage: python replay_cli.py CONFIG [ARGUMENTS...]
"""

import asyncio
import contextlib
import logging
import os
import sys

from home_control_room.collectors.govee import cli, plausibility
from home_control_room.collectors.govee.collector import Collector, run


async def short_run(collector, source):
    # Imported this late on purpose: the command itself must load bleak first, as in real
    # use, because bleak changes the log settings while it loads.
    from bluez_replay import (
        ADDRESS,
        DEVICE,
        FALSE_PAYLOAD,
        NAME,
        OTHER_ADDRESS,
        ReplayManager,
        install,
        manufacturer_data,
    )

    class SendingManager(ReplayManager):
        async def active_scan(self, *arguments):
            stop = await super().active_scan(*arguments)
            self.add_device()
            for _ in range(3):
                self.change(ManufacturerData=manufacturer_data())
            if "REPLAY_ATTACK" in os.environ:
                plausibility.START_PERIOD = -1.0  # the real sensor is known already
                other = f"{DEVICE}_other"
                self.add_device(device=other, address=OTHER_ADDRESS, payload=FALSE_PAYLOAD)
                self.change(ManufacturerData=manufacturer_data(FALSE_PAYLOAD))
                self.change(ManufacturerData=manufacturer_data())
            if "REPLAY_DATA" in os.environ:
                data = bytes.fromhex(os.environ["REPLAY_DATA"])
                self.change(ManufacturerData=manufacturer_data(data))
            if "REPLAY_LIBRARY_PROBLEMS" in os.environ:
                library = logging.getLogger("bleak.backends.bluezdbus.manager")
                library.warning("connection lost: %s", ADDRESS)
                try:
                    raise OSError(NAME)
                except OSError:
                    library.exception("failed for %s", ADDRESS)
            return stop

    install(SendingManager())
    if "REPLAY_CRASH" in os.environ:

        def crash():
            raise RuntimeError("invented crash")

        collector.tick = crash
    with contextlib.suppress(TimeoutError):
        async with asyncio.timeout(0.3):
            await run(collector, source, tick_interval=0.01)


if __name__ == "__main__":
    cli.Collector = lambda sensors: Collector(sensors, report_interval=0.1)
    cli.run = short_run
    sys.exit(cli.main(["--config", *sys.argv[1:]]))
