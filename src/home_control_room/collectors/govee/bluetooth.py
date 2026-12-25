"""Receive real advertisements over Bluetooth LE. This needs Linux with BlueZ.

Active scanning only: this module never connects to or pairs with a sensor.
"""

import sys
import time
from collections import OrderedDict
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from bleak import BleakScanner
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from bleak.exc import BleakError

from home_control_room.collectors.govee.collector import AdvertisementHandler
from home_control_room.collectors.govee.decoder import GOVEE_COMPANY_ID

SUPPORTED = sys.platform == "linux"

# bleak uses this value if BlueZ has no signal strength.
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

    A limit that we accept: BlueZ always sends the data of all manufacturers together. If
    a sensor sends data with another company ID, its last Govee data counts as new too.
    """

    # Limits the memory that a flood of invented device addresses can use.
    MAX_DEVICES = 1000
    # BlueZ forgets devices that it no longer receives, by default after 30 seconds. After
    # this time, the first data of a device cannot be a leftover from before the start.
    LEFTOVER_PERIOD = 60.0  # seconds

    def __init__(self, monotonic: Callable[[], float] = time.monotonic) -> None:
        self._monotonic = monotonic
        self._start = monotonic()
        self._used_data: OrderedDict[str, object] = OrderedDict()

    def is_new(self, address: str, data: AdvertisementData) -> bool:
        """Return whether this data was not used yet."""
        used = self._used_data.get(address)
        if used is None and self._monotonic() - self._start < self.LEFTOVER_PERIOD:
            # Possibly a leftover. The sensor sends its next data about 2 seconds later.
            self.mark_used(address, data)
            return False
        return data.platform_data[1]["ManufacturerData"] is not used

    def mark_used(self, address: str, data: AdvertisementData) -> None:
        """Remember this data, so that a repetition does not count as new."""
        self._used_data[address] = data.platform_data[1]["ManufacturerData"]
        self._used_data.move_to_end(address)
        if len(self._used_data) > self.MAX_DEVICES:
            self._used_data.popitem(last=False)


@asynccontextmanager
async def bluetooth_source(
    handler: AdvertisementHandler, *, monotonic: Callable[[], float] = time.monotonic
) -> AsyncIterator[None]:
    """Scan for Govee sensors and pass each new advertisement to the handler."""
    if not SUPPORTED:
        raise BluetoothError("real sensors need Linux with BlueZ, use --simulate instead")

    new_data = NewDataFilter(monotonic)

    def on_change(device: BLEDevice, data: AdvertisementData) -> None:
        payload = data.manufacturer_data.get(GOVEE_COMPANY_ID)
        if payload is None or not new_data.is_new(device.address, data):
            return
        name = data.local_name or device.name
        if not name or data.rssi == _NO_RSSI:
            return  # still unused: the next event may bring the missing part
        new_data.mark_used(device.address, data)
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
