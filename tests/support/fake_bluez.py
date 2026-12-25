"""A small imitation of the BlueZ service for tests. It uses no Bluetooth.

It offers one adapter and one device on the system bus from DBUS_SYSTEM_BUS_ADDRESS, and
prints each method that is called.

Usage: python fake_bluez.py DEVICE_NAME [--silent | --stuck]
--silent: the scan finds nothing. --stuck: the start of a scan never gets an answer.
Signal SIGUSR1 ends the scan, as if the adapter had been turned off.
"""

import asyncio
import signal
import sys

from dbus_fast import BusType, PropertyAccess, Variant
from dbus_fast.aio import MessageBus
from dbus_fast.service import ServiceInterface, dbus_method, dbus_property

ADAPTER = "/org/bluez/hci0"
READING = bytes.fromhex("0003215D6400")


def called(method):
    print(method, flush=True)


class Adapter(ServiceInterface):
    def __init__(self, stuck):
        super().__init__("org.bluez.Adapter1")
        self.scanning = False
        self.stuck = stuck

    @dbus_property(access=PropertyAccess.READ)
    def Address(self) -> "s":
        return "invented-adapter"

    @dbus_property(access=PropertyAccess.READ)
    def Powered(self) -> "b":
        return True

    @dbus_property(access=PropertyAccess.READ)
    def Roles(self) -> "as":
        return ["central"]

    @dbus_property(access=PropertyAccess.READ)
    def Discovering(self) -> "b":
        return self.scanning

    @dbus_method()
    def SetDiscoveryFilter(self, properties: "a{sv}"):
        called("SetDiscoveryFilter")

    @dbus_method()
    async def StartDiscovery(self):
        called("StartDiscovery")
        if self.stuck:
            await asyncio.Event().wait()
        self.scanning = True

    @dbus_method()
    def StopDiscovery(self):
        called("StopDiscovery")
        self.scanning = False


class Device(ServiceInterface):
    def __init__(self, name):
        super().__init__("org.bluez.Device1")
        self.device_name = name

    @dbus_property(access=PropertyAccess.READ)
    def Address(self) -> "s":
        return "invented-address"

    @dbus_property(access=PropertyAccess.READ)
    def Adapter(self) -> "o":
        return ADAPTER

    @dbus_property(access=PropertyAccess.READ)
    def Alias(self) -> "s":
        return self.device_name

    @dbus_property(access=PropertyAccess.READ)
    def Name(self) -> "s":
        return self.device_name

    @dbus_property(access=PropertyAccess.READ)
    def RSSI(self) -> "n":
        return -60

    @dbus_property(access=PropertyAccess.READ)
    def ManufacturerData(self) -> "a{qv}":
        return {0xEC88: Variant("ay", READING)}

    @dbus_method()
    def Connect(self):
        called("Connect")

    @dbus_method()
    def Pair(self):
        called("Pair")


async def main(name, silent, stuck):
    bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
    adapter, device = Adapter(stuck), Device(name)
    bus.export(ADAPTER, adapter)
    bus.export(f"{ADAPTER}/dev_fake", device)
    await bus.request_name("org.bluez")

    def end_scan():
        adapter.scanning = False

    asyncio.get_running_loop().add_signal_handler(signal.SIGUSR1, end_scan)
    called("ready")
    while True:
        await asyncio.sleep(0.05)
        if adapter.scanning and not silent:
            device.emit_properties_changed({"ManufacturerData": device.ManufacturerData})


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], "--silent" in sys.argv, "--stuck" in sys.argv))
