"""Tests of our own Bluetooth code with a fake scanner. No real Bluetooth is used."""

import asyncio
from types import SimpleNamespace
from typing import ClassVar

import pytest
from bleak.exc import (
    BleakBluetoothNotAvailableError,
    BleakBluetoothNotAvailableReason,
    BleakDBusError,
    BleakError,
)
from support.bluez_replay import FakeMonitor, install_monitor

from home_control_room.collectors.govee import bluetooth

NAME = "GVH5075_AB12"
PAYLOAD = bytes.fromhex("0003215D6400")
OTHER_PAYLOAD = bytes.fromhex("0080D0EC4B00")
# Written out on purpose: a wrong company ID in the code must make these tests fail.
GOVEE = 0xEC88


class FakeScanner:
    """Stands in for BleakScanner. It has no way to connect or pair."""

    start_error = None

    def __init__(self, callback, **options):
        type(self).last = self
        self.callback = callback
        self.options = options
        self.running = False

    async def start(self):
        if self.start_error:
            raise self.start_error
        self.running = True

    async def stop(self):
        self.running = False


@pytest.fixture(autouse=True)
def scanner(monkeypatch):
    monkeypatch.setattr(FakeScanner, "start_error", None)
    monkeypatch.setattr(bluetooth, "BleakScanner", FakeScanner)
    monkeypatch.setattr(bluetooth, "SUPPORTED", True)
    FakeScanner.monitor = FakeMonitor()
    install_monitor(FakeScanner.monitor, monkeypatch.setattr)
    return FakeScanner


class Receiver:
    """Stands in for the collector. It knows two sensors."""

    ROOMS: ClassVar = {(NAME, "one"): "bedroom", ("GVH5075_EF56", "two"): "bathroom"}

    def __init__(self):
        self.handled = []

    def identify(self, name, address):
        return self.ROOMS.get((name, address))

    def room_at(self, address):
        return next((room for (_, own), room in self.ROOMS.items() if own == address), None)

    def handle(self, *values):
        self.handled.append(values)


def event(payload=PAYLOAD, *, company=GOVEE, name=NAME, local_name=NAME, rssi=-60, address="one"):
    """Build the two callback arguments of bleak. Each event has its own data object."""
    data = {} if payload is None else {company: payload}
    return (
        SimpleNamespace(address=address, name=name),
        SimpleNamespace(
            local_name=local_name,
            manufacturer_data=data,
            rssi=rssi,
            platform_data=("path", {"ManufacturerData": dict(data)}),
        ),
    )


def receive(*events):
    """Send the events and return what reaches the collector."""
    receiver = Receiver()

    async def scenario():
        async with bluetooth.bluetooth_source(receiver):
            assert FakeScanner.last.running
            for arguments in events:
                FakeScanner.last.callback(*arguments)

    asyncio.run(scenario())
    assert not FakeScanner.last.running
    assert FakeScanner.monitor.closed
    return receiver.handled


def test_scan_is_active_and_reports_unchanged_advertisements(scanner):
    receive()
    assert scanner.last.options == {
        "scanning_mode": "active",
        "bluez": {"filters": {"DuplicateData": True}},
    }


def test_first_data_of_a_device_is_skipped():
    assert receive(event(PAYLOAD), event(OTHER_PAYLOAD)) == [("bedroom", OTHER_PAYLOAD, -60)]


def test_identical_new_advertisements_are_all_passed_on():
    assert receive(event(), event(), event()) == [("bedroom", PAYLOAD, -60)] * 2


def test_repeated_old_data_is_ignored():
    new = event()
    assert receive(event(), new, new, new) == [("bedroom", PAYLOAD, -60)]


def test_devices_are_tracked_separately():
    other = {"address": "two", "local_name": "GVH5075_EF56"}
    one, two = event(), event(rssi=-70, **other)
    assert receive(event(), event(**other), one, two, one, two) == [
        ("bedroom", PAYLOAD, -60),
        ("bathroom", PAYLOAD, -70),
    ]


def test_data_waits_for_a_missing_name():
    device, data = event(name=None, local_name=None)
    named = SimpleNamespace(address=device.address, name=NAME)
    assert receive(event(), (device, data), (named, data), (named, data)) == [
        ("bedroom", PAYLOAD, -60)
    ]


def test_advertised_name_wins_over_the_cached_device_name():
    current = event(name="GVH5075_0000", local_name=NAME)
    assert receive(event(), current) == [("bedroom", PAYLOAD, -60)]


def test_device_name_is_used_if_the_advertisement_has_no_name():
    assert receive(event(), event(local_name=None)) == [("bedroom", PAYLOAD, -60)]


def test_nothing_is_remembered_about_other_devices(monkeypatch):
    """Otherwise a flood of imitated sensors could fill the memory or push out the real one."""
    filters = []
    original = bluetooth.NewDataFilter

    def create(*arguments):
        filters.append(original(*arguments))
        return filters[0]

    monkeypatch.setattr(bluetooth, "NewDataFilter", create)
    used = event()
    others = [event(address=f"device {number}") for number in range(3000)]
    assert receive(event(), used, *others, used) == [("bedroom", PAYLOAD, -60)]
    assert filters[0]._used_data.keys() == {"bedroom"}


@pytest.mark.parametrize(
    "irrelevant",
    [
        {"name": None, "local_name": None},
        {"name": "GVH5075_9999", "local_name": "GVH5075_9999"},  # not configured
        {"address": "two"},  # the address of another sensor
        {"address": "unknown"},
        {"company": 0x004C},
        {"payload": None},
        {"rssi": -127},  # no signal strength
    ],
)
def test_irrelevant_events_are_ignored(irrelevant):
    assert receive(event(), event(**irrelevant)) == []


PRIVATE = f"{NAME} at invented-address sent 0003215d6400"


@pytest.mark.parametrize(
    ("error", "kind", "next_step"),
    [
        (BleakError(PRIVATE), "BleakError", "bluetoothctl show"),
        (FileNotFoundError(PRIVATE), "FileNotFoundError", "systemctl status bluetooth"),
        (RuntimeError(PRIVATE), "RuntimeError", "bluetoothctl show"),
        (
            BleakBluetoothNotAvailableError(PRIVATE, BleakBluetoothNotAvailableReason.POWERED_OFF),
            "POWERED_OFF",
            "bluetoothctl power on",
        ),
        (
            BleakDBusError("org.freedesktop.DBus.Error.AccessDenied", [PRIVATE]),
            "org.freedesktop.DBus.Error.AccessDenied",
            "group bluetooth",
        ),
        (BleakDBusError(PRIVATE, [PRIVATE]), "BleakDBusError", "bluetoothctl show"),
    ],
)
def test_start_failure_gives_type_and_next_step_only(scanner, monkeypatch, error, kind, next_step):
    monkeypatch.setattr(scanner, "start_error", error)
    with pytest.raises(bluetooth.BluetoothError) as raised:
        receive()
    text = str(raised.value)
    assert text.startswith(f"{kind}. ")
    assert next_step in text
    assert "GVH5075" not in text
    assert "invented-address" not in text
    assert "0003215d" not in text


def test_stop_failure_is_logged_without_details(scanner, monkeypatch, caplog):
    async def stop(self):
        self.running = False
        raise BleakError(PRIVATE)

    monkeypatch.setattr(scanner, "stop", stop)
    assert receive() == []
    assert len(caplog.messages) == 1
    assert "did not stop cleanly: BleakError. If the next start fails" in caplog.text
    assert "GVH5075" not in caplog.text


@pytest.mark.parametrize("stop_works", [True, False])
def test_lost_scan_raises_an_error_and_stops_cleanly(scanner, monkeypatch, caplog, stop_works):
    if not stop_works:

        async def stop(self):
            raise BleakError(PRIVATE)

        monkeypatch.setattr(scanner, "stop", stop)

    async def scenario():
        async with bluetooth.bluetooth_source(Receiver()) as check:
            check()  # no error while the scan works
            scanner.monitor.lost.set()
            await asyncio.sleep(0.01)
            check()

    with pytest.raises(bluetooth.BluetoothError, match=r"^the test ended the scan"):
        asyncio.run(scenario())
    assert scanner.monitor.closed
    assert scanner.last.running is not stop_works
    assert caplog.messages == []


def test_failure_of_the_monitor_itself_is_an_error_without_details(scanner, monkeypatch):
    async def broken():
        raise RuntimeError(PRIVATE)

    monkeypatch.setattr(scanner.monitor, "wait_until_lost", broken)

    async def scenario():
        async with bluetooth.bluetooth_source(Receiver()) as check:
            await asyncio.sleep(0.01)
            check()

    with pytest.raises(bluetooth.BluetoothError) as raised:
        asyncio.run(scenario())
    assert str(raised.value).startswith("RuntimeError. ")


def test_a_stop_that_hangs_is_given_up(scanner, monkeypatch, caplog):
    async def stop(self):
        self.running = False
        await asyncio.sleep(60)

    monkeypatch.setattr(scanner, "stop", stop)
    monkeypatch.setattr(bluetooth, "STOP_TIMEOUT", 0.01)
    receive()
    assert "did not stop cleanly: TimeoutError" in caplog.text


def test_data_from_any_device_is_a_sign_of_life(scanner):
    receive(event(None, name=None, local_name=None), event(name="other", local_name=None))
    assert scanner.monitor.signals == 2


def test_other_systems_do_not_touch_bluetooth(scanner, monkeypatch):
    monkeypatch.setattr(bluetooth, "SUPPORTED", False)
    monkeypatch.setattr(scanner, "last", None, raising=False)
    with pytest.raises(bluetooth.BluetoothError, match="Linux"):
        receive()
    assert scanner.last is None
