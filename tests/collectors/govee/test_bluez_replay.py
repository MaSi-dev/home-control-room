"""Check the bleak behaviour that NewDataFilter relies on, with replayed BlueZ signals.

If a test here fails after a bleak update, sensor data can look new when it is old, or the
other way round. Do not adapt the test: read NewDataFilter in bluetooth.py first.
"""

import asyncio

import pytest
from dbus_fast import Variant
from support.bluez_replay import (
    ADAPTER,
    DEVICE,
    NAME,
    PAYLOAD,
    ReplayManager,
    install,
    manufacturer_data,
)

from home_control_room.collectors.govee import bluetooth


class Replay:
    def __init__(self):
        self.bluez = ReplayManager()
        self.elapsed = 0.0
        self.received = []


@pytest.fixture
def replay(monkeypatch):
    """Run a scenario while the collector source is active."""

    def run(scenario):
        state = Replay()
        install(state.bluez, monkeypatch.setattr)

        async def main():
            async with bluetooth.bluetooth_source(
                lambda *values: state.received.append(values),
                name_endings=(NAME,),
                monotonic=lambda: state.elapsed,
            ):
                scenario(state, state.bluez)

        asyncio.run(main())
        assert not state.bluez._advertisement_callbacks[ADAPTER]
        assert not state.bluez._device_removed_callbacks

    return run


def signal(strength):
    return Variant("n", strength)


def test_each_identical_advertisement_counts_as_new(replay):
    def scenario(state, bluez):
        bluez.add_device()
        for _ in range(3):
            bluez.change(ManufacturerData=manufacturer_data())
        bluez.change(ManufacturerData=manufacturer_data(), RSSI=signal(-61))
        assert state.received == [(NAME, PAYLOAD, -60)] * 3 + [(NAME, PAYLOAD, -61)]

    replay(scenario)


def test_changes_without_new_sensor_data_do_not_count(replay):
    def scenario(state, bluez):
        bluez.add_device()
        bluez.change(ManufacturerData=manufacturer_data())
        state.received.clear()

        for state.elapsed in (10, 1000):
            bluez.change(Alias=Variant("s", f"other {NAME}"))
            bluez.change(RSSI=signal(-70))
            bluez.change(TxPower=Variant("n", 0))
            bluez.change(removed=["RSSI"])
            bluez.change(RSSI=signal(-65))
        assert state.received == []

        bluez.change(ManufacturerData=manufacturer_data())
        assert state.received == [(NAME, PAYLOAD, -65)]

    replay(scenario)


def test_data_from_before_the_start_does_not_count(replay):
    def scenario(state, bluez):
        callbacks = bluez._advertisement_callbacks[ADAPTER]
        callback = callbacks.pop()
        bluez.add_device()  # BlueZ knew the device before the scan started
        callbacks.append(callback)

        state.elapsed = 59
        bluez.change(RSSI=signal(-70))
        bluez.change(RSSI=signal(-71))
        assert state.received == []
        bluez.change(ManufacturerData=manufacturer_data())
        assert state.received == [(NAME, PAYLOAD, -71)]

    replay(scenario)


@pytest.mark.parametrize("elapsed", [60, 61, 599.9])
def test_first_data_counts_when_it_cannot_be_a_leftover(replay, elapsed):
    def scenario(state, bluez):
        state.elapsed = elapsed
        bluez.add_device()
        assert state.received == [(NAME, PAYLOAD, -60)]
        bluez.change(RSSI=signal(-70))
        assert len(state.received) == 1

    replay(scenario)


@pytest.mark.parametrize("missing", ["signal strength", "name"])
def test_incomplete_first_data_long_after_the_start_is_not_lost(replay, missing):
    def scenario(state, bluez):
        state.elapsed = 1000
        if missing == "name":
            bluez.add_device(name="Unknown")
            assert state.received == []
            bluez.change(Name=Variant("s", NAME))
        else:
            bluez.add_device(rssi=-127)
            assert state.received == []
            bluez.change(RSSI=signal(-60))
        bluez.change(RSSI=signal(-66))
        assert state.received == [(NAME, PAYLOAD, -60)]

    replay(scenario)


def test_data_waits_for_a_missing_signal_strength(replay):
    def scenario(state, bluez):
        bluez.add_device()
        bluez.change(removed=["RSSI"])
        bluez.change(ManufacturerData=manufacturer_data())
        assert state.received == []
        bluez.change(RSSI=signal(-65))
        bluez.change(RSSI=signal(-66))
        assert state.received == [(NAME, PAYLOAD, -65)]

    replay(scenario)


def test_device_that_bluez_removed_and_found_again_counts_as_new(replay):
    def scenario(state, bluez):
        bluez.add_device()
        assert DEVICE in bluez.scanner.seen_devices
        bluez.remove_device()
        assert DEVICE not in bluez.scanner.seen_devices  # bleak's callback has run
        assert state.received == []
        bluez.add_device(rssi=-80)
        assert state.received == [(NAME, PAYLOAD, -80)]

    replay(scenario)


def test_bluez_is_told_to_report_unchanged_advertisements(replay):
    def scenario(state, bluez):
        assert bluez.filters == {"Transport": "le", "DuplicateData": True}

    replay(scenario)
