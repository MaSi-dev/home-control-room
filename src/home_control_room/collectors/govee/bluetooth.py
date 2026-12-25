"""Receive real advertisements over Bluetooth LE. This needs Linux with BlueZ.

Active scanning only: this module never connects to or pairs with a sensor.
"""

import sys
from collections import OrderedDict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from bleak import BleakScanner
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from bleak.exc import BleakError

from home_control_room.collectors.govee.collector import AdvertisementHandler
from home_control_room.collectors.govee.decoder import GOVEE_COMPANY_ID

SUPPORTED = sys.platform == "linux"

# bleak uses this value if BlueZ has no signal strength, for example after it cleared
# old data. That is not a new advertisement.
_NO_RSSI = -127


class BluetoothError(Exception):
    """Bluetooth is not available."""


class NewDataFilter:
    """Tell new sensor data from old data that bleak repeats.

    bleak calls us for every change of a Bluetooth device, for example if only its signal
    strength or alias changed. It then passes the last known sensor data again, and its
    public API does not say what has changed.

    We rely on this internal behaviour of bleak's BlueZ backend: `platform_data[1]` holds
    the device properties, and bleak keeps the same `ManufacturerData` object in there
    until BlueZ sends new manufacturer data. Each new advertisement brings a new object,
    even if its content is identical. So the identity (`is`) of the object is compared,
    never its value: a sensor with stable values must count as active.

    bleak does not guarantee this. Therefore pyproject.toml locks the exact bleak version,
    and tests/collectors/govee/test_bluez_replay.py checks it against the real bleak code.
    """

    # Limits the memory that a flood of invented device addresses can use.
    MAX_DEVICES = 1000

    def __init__(self) -> None:
        self._last_data: OrderedDict[str, object] = OrderedDict()

    def is_new(self, address: str, data: AdvertisementData) -> bool:
        current = data.platform_data[1]["ManufacturerData"]
        previous = self._last_data.pop(address, None)
        self._last_data[address] = current
        if len(self._last_data) > self.MAX_DEVICES:
            self._last_data.popitem(last=False)
        # The first data of a device may be a leftover from before the start, so it is
        # skipped. The sensor sends the next one about 2 seconds later.
        return previous is not None and current is not previous


@asynccontextmanager
async def bluetooth_source(handler: AdvertisementHandler) -> AsyncIterator[None]:
    """Scan for Govee sensors and pass each new advertisement to the handler."""
    if not SUPPORTED:
        raise BluetoothError("real sensors need Linux with BlueZ, use --simulate instead")

    new_data = NewDataFilter()

    def on_change(device: BLEDevice, data: AdvertisementData) -> None:
        payload = data.manufacturer_data.get(GOVEE_COMPANY_ID)
        if payload is None or not new_data.is_new(device.address, data):
            return
        name = data.local_name or device.name
        if name and data.rssi != _NO_RSSI:
            handler(name, payload, data.rssi)

    scanner = BleakScanner(
        on_change,
        # The sensor sends its full data only in reply to a scan request.
        scanning_mode="active",
        # Without this, BlueZ hides advertisements whose values have not changed, and a
        # sensor with stable values would look silent.
        bluez={"filters": {"DuplicateData": True}},
    )
    try:
        await scanner.start()
    except (BleakError, OSError) as error:
        raise BluetoothError(str(error)) from error
    try:
        yield
    finally:
        await scanner.stop()
