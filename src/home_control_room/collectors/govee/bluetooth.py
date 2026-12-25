"""Receive real advertisements over Bluetooth LE. This needs Linux with BlueZ.

Active scanning only: this module never connects to or pairs with a sensor.
"""

import asyncio
import logging
import re
import sys
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

from bleak import BleakScanner
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from bleak.exc import BleakBluetoothNotAvailableError, BleakDBusError

from home_control_room.collectors.govee.collector import Receiver, SourceCheck
from home_control_room.collectors.govee.decoder import GOVEE_COMPANY_ID

if TYPE_CHECKING:
    from home_control_room.collectors.govee.bluez_monitor import BlueZMonitor

SUPPORTED = sys.platform == "linux"
# BlueZ normally answers at once. Without a limit, a call that hangs would look like a
# running collector.
START_TIMEOUT = 30.0  # seconds
STOP_TIMEOUT = 5.0  # seconds

# bleak uses this value if BlueZ has no signal strength.
_NO_RSSI = -127


logger = logging.getLogger(__name__)


class BluetoothError(Exception):
    """Bluetooth is not available."""


def _error_type(error: Exception) -> str:
    """Name the kind of error without its details, which may contain names or addresses."""
    if isinstance(error, BleakBluetoothNotAvailableError):
        return error.reason.name
    if isinstance(error, BleakDBusError) and re.fullmatch(
        r"org\.(bluez|freedesktop\.DBus)\.Error\.[A-Za-z]+", error.dbus_error
    ):
        return error.dbus_error
    return type(error).__name__


def _next_step(error_type: str) -> str:
    if error_type == "POWERED_OFF":
        return "Turn it on with: bluetoothctl power on"
    if "DENIED" in error_type.upper():
        return "Your user needs access to Bluetooth: add it to the group bluetooth, log in again."
    return "Check it with: bluetoothctl show, and: systemctl status bluetooth"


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

    A limit that we accept: if BlueZ sends the data of several manufacturers together, old
    Govee data in there counts as new too. BlueZ 5.82 should not do this with our settings:
    its source code clears the old data first if DuplicateData is on.
    """

    # BlueZ forgets devices that it no longer receives, by default after 30 seconds
    # (TemporaryTimeout in /etc/bluetooth/main.conf). After this time, the first data of a
    # device cannot be a leftover from before the start.
    LEFTOVER_PERIOD = 60.0  # seconds

    def __init__(self, monotonic: Callable[[], float] = time.monotonic) -> None:
        self._monotonic = monotonic
        self._start = monotonic()
        # Only for configured sensors, so other devices cannot fill the memory.
        self._used_data: dict[str, object] = {}

    def is_new(self, room: str, data: AdvertisementData) -> bool:
        """Return whether this data was not used yet."""
        used = self._used_data.get(room)
        if used is None and self._monotonic() - self._start < self.LEFTOVER_PERIOD:
            # Possibly a leftover. The sensor sends its next data about 2 seconds later.
            self.mark_used(room, data)
            return False
        return data.platform_data[1]["ManufacturerData"] is not used

    def mark_used(self, room: str, data: AdvertisementData) -> None:
        """Remember this data, so that a repetition does not count as new."""
        self._used_data[room] = data.platform_data[1]["ManufacturerData"]


async def connect_monitor() -> "BlueZMonitor":
    # Imported here, because its D-Bus library is only installed on Linux.
    from home_control_room.collectors.govee.bluez_monitor import BlueZMonitor, keep_bleak_passive

    keep_bleak_passive()
    monitor = BlueZMonitor()
    try:
        await monitor.connect()
    except BaseException:
        monitor.close()
        raise
    return monitor


@asynccontextmanager
async def bluetooth_source(
    receiver: Receiver, *, monotonic: Callable[[], float] = time.monotonic
) -> AsyncIterator[SourceCheck]:
    """Scan for the configured sensors and pass each new advertisement to the receiver.

    The check raises a BluetoothError if BlueZ no longer scans for us. The collector then
    ends, and the system service starts it again with a clean state.
    """
    if not SUPPORTED:
        raise BluetoothError("real sensors need Linux with BlueZ, use --simulate instead")

    new_data = NewDataFilter(monotonic)

    def on_change(device: BLEDevice, data: AdvertisementData) -> None:
        monitor.signal_received()
        # Data without a name or signal strength stays unused: the next event may bring it.
        name = data.local_name or device.name
        payload = data.manufacturer_data.get(GOVEE_COMPANY_ID)
        if not name or payload is None:
            return
        # Other devices are ignored before anything is remembered about them. So even a flood of
        # imitated sensors needs no memory and does not disturb the real one.
        room = receiver.identify(name, device.address)
        if room is None:
            # Data that arrived under another name must not count later, when only the name
            # changes. If the name is just not known yet, we do not get here: see above.
            owner = receiver.room_at(device.address)
            if owner is not None:
                new_data.mark_used(owner, data)
            return
        if not new_data.is_new(room, data) or data.rssi == _NO_RSSI:
            return
        new_data.mark_used(room, data)
        receiver.handle(room, payload, data.rssi)

    monitor = None
    try:
        async with asyncio.timeout(START_TIMEOUT):
            monitor = await connect_monitor()
            scanner = BleakScanner(
                on_change,
                # The sensor sends its full data only in reply to a scan request.
                scanning_mode="active",
                # Without this, BlueZ hides advertisements whose values have not changed, and
                # a sensor with stable values would look silent.
                bluez={"filters": {"DuplicateData": True}},
            )
            await scanner.start()
    except Exception as error:
        if monitor:
            monitor.close()
        kind = _error_type(error)
        raise BluetoothError(f"{kind}. {_next_step(kind)}") from None

    lost = asyncio.create_task(monitor.wait_until_lost())

    def check() -> None:
        if not lost.done():
            return
        error = lost.exception()
        reason = _error_type(error) if error else lost.result()
        raise BluetoothError(f"{reason}. Start the collector again. The system service does this.")

    try:
        yield check
    finally:
        was_lost = lost.done()
        lost.cancel()
        monitor.close()
        try:
            # A clean stop also resets a stuck scan in BlueZ 5.82. But if the service is gone,
            # its scan is gone too, and there is nothing to stop.
            if not monitor.service_gone:
                async with asyncio.timeout(STOP_TIMEOUT):
                    await scanner.stop()
        except Exception as error:
            if not was_lost:  # otherwise expected, and the reason is reported already
                logger.warning(
                    "the Bluetooth scan did not stop cleanly: %s. If the next start fails, "
                    "restart the Bluetooth service.",
                    _error_type(error),
                )
