"""Run the real command against the D-Bus from DBUS_SYSTEM_BUS_ADDRESS, with short times.

Usage: python bus_cli.py CONFIG
"""

import functools
import signal
import sys

from bleak import BleakScanner
from bleak.backends.bluezdbus.scanner import BleakScannerBlueZDBus

from home_control_room.collectors.govee import bluetooth, bluez_monitor, cli
from home_control_room.collectors.govee.collector import Collector, run

if __name__ == "__main__":
    # Programs that a shell runs in the background ignore Ctrl+C, and we would inherit that.
    signal.signal(signal.SIGINT, signal.default_int_handler)
    # Always the BlueZ code of bleak, so that this never uses the Bluetooth of a Mac.
    bluetooth.BleakScanner = functools.partial(BleakScanner, backend=BleakScannerBlueZDBus)
    bluetooth.SUPPORTED = True
    bluez_monitor.CHECK_INTERVAL = 0.1
    bluez_monitor.ANSWER_TIMEOUT = 0.5
    bluez_monitor.SIGNAL_LIMIT = 1.0
    bluetooth.START_TIMEOUT = 1.0
    bluetooth.STOP_TIMEOUT = 0.5
    cli.Collector = functools.partial(Collector, report_interval=0.2)
    cli.run = functools.partial(run, tick_interval=0.02)
    sys.exit(cli.main(["--config", sys.argv[1]]))
