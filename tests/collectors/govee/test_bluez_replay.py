"""Check the bleak behaviour that NewDataFilter relies on.

Synthetic BlueZ signals run through the real code of the installed bleak version: its
D-Bus manager, its scanner and our callback. Only the D-Bus connection is replaced, so no
Bluetooth is used, and this runs on every system.

If a test here fails after a bleak update, sensor data can look new when it is old, or the
other way round. Do not adapt the test: read NewDataFilter in bluetooth.py first.
"""

import asyncio
import functools

import pytest
from bleak import BleakScanner
from bleak.backends.bluezdbus import scanner as bluez_scanner
from bleak.backends.bluezdbus.manager import BlueZManager
from dbus_fast import Message, MessageType, Variant

from home_control_room.collectors.govee import bluetooth

ADAPTER = "/org/bluez/hci0"
DEVICE = f"{ADAPTER}/dev_fake"
NAME = "GVH5075_AB12"
PAYLOAD = bytes.fromhex("0003215D6400")


class ReplayManager(BlueZManager):
    """bleak's BlueZ manager without a D-Bus connection."""

    filters = None

    def get_default_adapter(self):
        return ADAPTER

    async def active_scan(self, adapter_path, filters, on_advertisement, on_removed):
        self.filters = {name: variant.value for name, variant in filters.items()}
        self._advertisement_callbacks[adapter_path].append(on_advertisement)

        async def stop():
            self._advertisement_callbacks[adapter_path].remove(on_advertisement)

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

    def add_device(self, *, rssi=-60):
        properties = {
            "Address": Variant("s", "fake"),
            "Adapter": Variant("o", ADAPTER),
            "Alias": Variant("s", NAME),
            "Name": Variant("s", NAME),
            "RSSI": Variant("n", rssi),
            "ManufacturerData": manufacturer_data(),
        }
        self._send(
            "/",
            "org.freedesktop.DBus.ObjectManager",
            "InterfacesAdded",
            "oa{sa{sv}}",
            [DEVICE, {"org.bluez.Device1": properties}],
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


@pytest.fixture
def replay(monkeypatch):
    """Run a scenario with (manager, received events) and a running collector source."""

    def run(scenario):
        async def main():
            manager = ReplayManager()

            async def get_manager():
                return manager

            monkeypatch.setattr(bluez_scanner, "get_global_bluez_manager", get_manager)
            monkeypatch.setattr(
                bluetooth,
                "BleakScanner",
                functools.partial(BleakScanner, backend=bluez_scanner.BleakScannerBlueZDBus),
            )
            monkeypatch.setattr(bluetooth, "SUPPORTED", True)
            received = []
            async with bluetooth.bluetooth_source(lambda *values: received.append(values)):
                scenario(manager, received)

        asyncio.run(main())

    return run


def test_each_identical_advertisement_counts_as_new(replay):
    def scenario(bluez, received):
        bluez.add_device()
        for _ in range(3):
            bluez.change(ManufacturerData=manufacturer_data())
        bluez.change(ManufacturerData=manufacturer_data(), RSSI=Variant("n", -61))
        assert received == [(NAME, PAYLOAD, -60)] * 3 + [(NAME, PAYLOAD, -61)]

    replay(scenario)


def test_changes_without_new_sensor_data_do_not_count(replay):
    def scenario(bluez, received):
        bluez.add_device()
        bluez.change(ManufacturerData=manufacturer_data())
        received.clear()

        bluez.change(Alias=Variant("s", f"other {NAME}"))
        bluez.change(RSSI=Variant("n", -70))
        bluez.change(TxPower=Variant("n", 0))
        bluez.change(removed=["RSSI"])
        bluez.change(RSSI=Variant("n", -65))
        assert received == []

        bluez.change(ManufacturerData=manufacturer_data())
        assert received == [(NAME, PAYLOAD, -65)]

    replay(scenario)


def test_data_from_before_the_start_does_not_count(replay):
    def scenario(bluez, received):
        callbacks = bluez._advertisement_callbacks[ADAPTER]
        callback = callbacks.pop()
        bluez.add_device()  # BlueZ knew the device before the scan started
        callbacks.append(callback)

        bluez.change(RSSI=Variant("n", -70))
        assert received == []
        bluez.change(ManufacturerData=manufacturer_data())
        assert received == [(NAME, PAYLOAD, -70)]

    replay(scenario)


def test_device_that_bluez_removed_and_found_again_counts_as_new(replay):
    def scenario(bluez, received):
        bluez.add_device()
        bluez._send(
            "/",
            "org.freedesktop.DBus.ObjectManager",
            "InterfacesRemoved",
            "oas",
            [DEVICE, ["org.bluez.Device1"]],
        )
        assert received == []
        bluez.add_device(rssi=-80)
        assert received == [(NAME, PAYLOAD, -80)]

    replay(scenario)


def test_bluez_is_told_to_report_unchanged_advertisements(replay):
    def scenario(bluez, received):
        assert bluez.filters == {"Transport": "le", "DuplicateData": True}

    replay(scenario)
