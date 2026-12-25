"""Receive real advertisements over Bluetooth LE.

Active scanning only: this module never connects to or pairs with a sensor.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from bleak import BleakScanner
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from bleak.exc import BleakError

from home_control_room.collectors.govee.collector import AdvertisementHandler
from home_control_room.collectors.govee.decoder import GOVEE_COMPANY_ID

# bleak uses this value on Linux if BlueZ has no signal strength. That happens when
# BlueZ clears old data, so it is not a new advertisement.
_NO_RSSI = -127


class BluetoothError(Exception):
    """Bluetooth is not available."""


@asynccontextmanager
async def bluetooth_source(handler: AdvertisementHandler) -> AsyncIterator[None]:
    """Scan for Govee sensors and pass each advertisement to the handler."""

    def on_advertisement(device: BLEDevice, data: AdvertisementData) -> None:
        name = data.local_name or device.name
        payload = data.manufacturer_data.get(GOVEE_COMPANY_ID)
        if name and payload is not None and data.rssi != _NO_RSSI:
            handler(name, payload, data.rssi)

    scanner = BleakScanner(
        on_advertisement,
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
