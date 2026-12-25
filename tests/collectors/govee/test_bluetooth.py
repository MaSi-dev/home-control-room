import asyncio
import sys
from types import SimpleNamespace

import pytest
from bleak.exc import BleakError

from home_control_room.collectors.govee import bluetooth
from home_control_room.collectors.govee.decoder import GOVEE_COMPANY_ID

NAME = "GVH5075_AB12"
PAYLOAD = bytes.fromhex("0003215D6400")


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


@pytest.fixture
def scanner(monkeypatch):
    monkeypatch.setattr(FakeScanner, "start_error", None)
    monkeypatch.setattr(bluetooth, "BleakScanner", FakeScanner)
    return FakeScanner


def receive(*advertisements):
    """Send (device name, local name, manufacturer data, RSSI) and return the handled ones."""
    handled = []

    async def scenario():
        async with bluetooth.bluetooth_source(lambda *values: handled.append(values)):
            assert FakeScanner.last.running
            for device_name, local_name, data, rssi in advertisements:
                FakeScanner.last.callback(
                    SimpleNamespace(name=device_name),
                    SimpleNamespace(local_name=local_name, manufacturer_data=data, rssi=rssi),
                )

    asyncio.run(scenario())
    assert not FakeScanner.last.running
    return handled


def test_scan_is_active_and_reports_unchanged_advertisements(scanner):
    receive()
    assert scanner.last.options == {
        "scanning_mode": "active",
        "bluez": {"filters": {"DuplicateData": True}},
    }


@pytest.mark.skipif(sys.platform != "linux", reason="BlueZ is only available on Linux")
def test_bluez_backend_receives_the_duplicate_setting(monkeypatch):
    created = []

    class RecordingScanner(bluetooth.BleakScanner):
        def __init__(self, *args, **options):
            super().__init__(*args, **options)
            created.append(self)

        async def start(self):
            raise BleakError("no need to scan")

    monkeypatch.setattr(bluetooth, "BleakScanner", RecordingScanner)
    with pytest.raises(bluetooth.BluetoothError):
        receive()
    assert created[0]._backend._filters["DuplicateData"].value is True


def test_identical_advertisements_are_all_passed_on(scanner):
    advertisement = (NAME, NAME, {GOVEE_COMPANY_ID: PAYLOAD}, -60)
    assert receive(advertisement, advertisement) == [(NAME, PAYLOAD, -60)] * 2


def test_device_name_is_used_if_the_advertisement_has_no_name(scanner):
    assert receive((NAME, None, {GOVEE_COMPANY_ID: PAYLOAD}, -60)) == [(NAME, PAYLOAD, -60)]


def test_irrelevant_events_are_ignored(scanner):
    assert (
        receive(
            (None, None, {GOVEE_COMPANY_ID: PAYLOAD}, -60),  # no name yet
            (NAME, NAME, {0x004C: PAYLOAD}, -60),  # other company
            (NAME, NAME, {}, -60),
            (NAME, NAME, {GOVEE_COMPANY_ID: PAYLOAD}, -127),  # BlueZ cleared old data
        )
        == []
    )


@pytest.mark.parametrize("error", [BleakError("no adapter"), FileNotFoundError("no D-Bus")])
def test_start_failure_is_reported_clearly(scanner, monkeypatch, error):
    monkeypatch.setattr(scanner, "start_error", error)
    with pytest.raises(bluetooth.BluetoothError, match="no "):
        receive()
