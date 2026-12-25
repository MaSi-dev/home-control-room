"""Replay synthetic BlueZ signals through the real code of the installed bleak version.

Only the D-Bus connection is replaced, so no Bluetooth is used and this runs everywhere.
"""

import asyncio
import functools

from bleak import BleakScanner
from bleak.backends.bluezdbus import scanner as bluez_scanner
from bleak.backends.bluezdbus.manager import BlueZManager, DeviceRemovedCallbackAndState
from dbus_fast import Message, MessageType, Variant

from home_control_room.collectors.govee import bluetooth

ADAPTER = "/org/bluez/hci0"
DEVICE = f"{ADAPTER}/dev_fake"
ADDRESS = "02:00:00:00:00:" + "A1"  # see sensors.py
NAME = "GVH5075_AB12"
PAYLOAD = bytes.fromhex("0003215D6400")
FALSE_PAYLOAD = bytes.fromhex("00055A8E6400")  # 35.0 °C and 95.0 %
OTHER_ADDRESS = "02:00:00:00:00:" + "FF"
# No message may contain any of these.
PRIVATE = ("GVH5075", ADDRESS, OTHER_ADDRESS, DEVICE)


class ReplayManager(BlueZManager):
    """bleak's BlueZ manager without a D-Bus connection."""

    filters = None

    def get_default_adapter(self):
        return ADAPTER

    async def active_scan(self, adapter_path, filters, on_advertisement, on_removed):
        self.scanner = on_advertisement.__self__
        self.filters = {name: variant.value for name, variant in filters.items()}
        # Register both callbacks in the same way as the real method.
        removed_callback = DeviceRemovedCallbackAndState(on_removed, adapter_path)
        self._advertisement_callbacks[adapter_path].append(on_advertisement)
        self._device_removed_callbacks.append(removed_callback)

        async def stop():
            self._advertisement_callbacks[adapter_path].remove(on_advertisement)
            self._device_removed_callbacks.remove(removed_callback)

        return stop

    def _send(self, path, interface, member, signature, body):
        message = Message(
            message_type=MessageType.SIGNAL,
            sender=":1.1",
            path=path,
            interface=interface,
            member=member,
            signature=signature,
            body=body,
        )
        self._parse_msg(message)

    def add_device(
        self,
        *,
        rssi=-60,
        name=NAME,
        device=DEVICE,
        address=ADDRESS,
        address_type="public",
        payload=PAYLOAD,
    ):
        """Without a name, BlueZ makes an alias from the address."""
        properties = {
            "Address": Variant("s", address),
            "AddressType": Variant("s", address_type),
            "Adapter": Variant("o", ADAPTER),
            "Alias": Variant("s", name or address.replace(":", "-")),
            "RSSI": Variant("n", rssi),
            "ManufacturerData": manufacturer_data(payload),
        }
        if name:
            properties["Name"] = Variant("s", name)
        self._send(
            "/",
            "org.freedesktop.DBus.ObjectManager",
            "InterfacesAdded",
            "oa{sa{sv}}",
            [device, {"org.bluez.Device1": properties}],
        )

    def remove_device(self, device=DEVICE):
        self._send(
            "/",
            "org.freedesktop.DBus.ObjectManager",
            "InterfacesRemoved",
            "oas",
            [device, ["org.bluez.Device1"]],
        )

    def change(self, removed=(), **changed):
        self._send(
            DEVICE,
            "org.freedesktop.DBus.Properties",
            "PropertiesChanged",
            "sa{sv}as",
            ["org.bluez.Device1", changed, list(removed)],
        )


def manufacturer_data(payload=PAYLOAD):
    return Variant("a{qv}", {0xEC88: Variant("ay", payload)})


class FakeMonitor:
    """Stands in for BlueZMonitor, which needs a D-Bus connection."""

    def __init__(self):
        self.signals = 0
        self.closed = False
        self.service_gone = False
        self.lost = asyncio.Event()

    def signal_received(self):
        self.signals += 1

    async def wait_until_lost(self):
        await self.lost.wait()
        return "the test ended the scan"

    def close(self):
        self.closed = True


def install_monitor(monitor, replace=setattr):
    async def connect_monitor():
        return monitor

    replace(bluetooth, "connect_monitor", connect_monitor)


def install(manager, replace=setattr):
    """Let the collector use this manager instead of a real Bluetooth adapter."""

    async def get_manager():
        return manager

    replace(bluez_scanner, "get_global_bluez_manager", get_manager)
    scanner = functools.partial(BleakScanner, backend=bluez_scanner.BleakScannerBlueZDBus)
    replace(bluetooth, "BleakScanner", scanner)
    replace(bluetooth, "SUPPORTED", True)
    install_monitor(FakeMonitor(), replace)
