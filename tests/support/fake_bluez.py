"""A small imitation of the BlueZ service for tests. It uses no Bluetooth.

It offers one adapter and one device on the system bus from DBUS_SYSTEM_BUS_ADDRESS, and
prints each method that is called.

Usage: python fake_bluez.py DEVICE_NAME [--silent | --stuck]
--silent: the scan finds nothing. --stuck: the start of a scan never gets an answer.
Signal SIGUSR1 ends the scan, as if the adapter had been turned off.
Signal SIGUSR2 adds a second device with the same name and false values.
"""

import asyncio
import signal
import sys

from dbus_fast import BusType, PropertyAccess, Variant
from dbus_fast.aio import MessageBus
from dbus_fast.service import ServiceInterface, dbus_method, dbus_property

ADAPTER = "/org/bluez/hci0"
ADDRESS = "02:00:00:00:00:" + "A1"  # see sensors.py
IMITATOR = "02:00:00:00:00:" + "FF"
READING = bytes.fromhex("0003215D6400")
FALSE_READING = bytes.fromhex("00055A8E6400")  # 35.0 °C and 95.0 %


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
    def __init__(self, name, address=ADDRESS, reading=READING):
        super().__init__("org.bluez.Device1")
        self.device_name = name
        self.address = address
        self.reading = reading

    @dbus_property(access=PropertyAccess.READ)
    def Address(self) -> "s":
        return self.address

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
        return {0xEC88: Variant("ay", self.reading)}

    @dbus_method()
    def Connect(self):
        called("Connect")

    @dbus_method()
    def Pair(self):
        called("Pair")


async def main(name, silent, stuck):
    bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
    adapter, devices = Adapter(stuck), [Device(name)]
    bus.export(ADAPTER, adapter)
    bus.export(f"{ADAPTER}/dev_fake", devices[0])
    await bus.request_name("org.bluez")

    def end_scan():
        adapter.scanning = False

    def imitate():
        devices.append(Device(name, IMITATOR, FALSE_READING))
        bus.export(f"{ADAPTER}/dev_imitator", devices[-1])

    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGUSR1, end_scan)
    loop.add_signal_handler(signal.SIGUSR2, imitate)
    called("ready")
    while True:
        await asyncio.sleep(0.05)
        if adapter.scanning and not silent:
            for device in devices:
                device.emit_properties_changed({"ManufacturerData": device.ManufacturerData})


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], "--silent" in sys.argv, "--stuck" in sys.argv))
