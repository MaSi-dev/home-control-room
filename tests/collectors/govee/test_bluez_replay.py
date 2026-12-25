"""Check the bleak behaviour that NewDataFilter relies on, with replayed BlueZ signals.

If a test here fails after a bleak update, sensor data can look new when it is old, or the
other way round. Do not adapt the test: read NewDataFilter in bluetooth.py first.
"""

import asyncio
import gc
import json
import tracemalloc

import pytest
from dbus_fast import Variant
from support.bluez_replay import (
    ADAPTER,
    ADDRESS,
    DEVICE,
    NAME,
    PAYLOAD,
    ReplayManager,
    install,
    manufacturer_data,
)
from support.sensors import BEDROOM, address

from home_control_room.collectors.govee import bluetooth
from home_control_room.collectors.govee.collector import Collector
from home_control_room.collectors.govee.simulator import encode

ROOM = "attic"


class Recorder:
    """Stands in for the collector. It knows one sensor."""

    def __init__(self, received):
        self.received = received

    def identify(self, name, address):
        return ROOM if (name, address) == (NAME, ADDRESS) else None

    def room_at(self, address):
        return ROOM if address == ADDRESS else None

    def handle(self, *values):
        self.received.append(values)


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
                Recorder(state.received), monotonic=lambda: state.elapsed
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
        assert state.received == [(ROOM, PAYLOAD, -60)] * 3 + [(ROOM, PAYLOAD, -61)]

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
        assert state.received == [(ROOM, PAYLOAD, -65)]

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
        assert state.received == [(ROOM, PAYLOAD, -71)]

    replay(scenario)


@pytest.mark.parametrize("elapsed", [60, 61, 599.9])
def test_first_data_counts_when_it_cannot_be_a_leftover(replay, elapsed):
    def scenario(state, bluez):
        state.elapsed = elapsed
        bluez.add_device()
        assert state.received == [(ROOM, PAYLOAD, -60)]
        bluez.change(RSSI=signal(-70))
        assert len(state.received) == 1

    replay(scenario)


@pytest.mark.parametrize("missing", ["signal strength", "name"])
def test_incomplete_first_data_long_after_the_start_is_not_lost(replay, missing):
    def scenario(state, bluez):
        state.elapsed = 1000
        if missing == "name":
            bluez.add_device(name=None)
            assert state.received == []
            bluez.change(Name=Variant("s", NAME), Alias=Variant("s", NAME))
        else:
            bluez.add_device(rssi=-127)
            assert state.received == []
            bluez.change(RSSI=signal(-60))
        bluez.change(RSSI=signal(-66))
        assert state.received == [(ROOM, PAYLOAD, -60)]

    replay(scenario)


@pytest.mark.parametrize("name", ["GVH5075_0000", f"{NAME} "])
def test_data_that_arrived_under_another_name_never_counts(replay, name):
    def scenario(state, bluez):
        state.elapsed = 1000
        bluez.add_device(name=name)
        bluez.change(Name=Variant("s", NAME), Alias=Variant("s", NAME))
        bluez.change(RSSI=signal(-66))
        assert state.received == []
        bluez.change(ManufacturerData=manufacturer_data())  # new data with the right name
        assert state.received == [(ROOM, PAYLOAD, -66)]

        # The same later, with a sensor that was received before.
        state.received.clear()
        bluez.change(Name=Variant("s", name), Alias=Variant("s", name))
        bluez.change(ManufacturerData=manufacturer_data())
        bluez.change(Name=Variant("s", NAME), Alias=Variant("s", NAME))
        assert state.received == []
        bluez.change(Name=Variant("s", NAME), ManufacturerData=manufacturer_data())
        assert state.received == [(ROOM, PAYLOAD, -66)]

    replay(scenario)


@pytest.mark.parametrize("address_type", ["public", "random"])
def test_type_of_the_address_does_not_matter(replay, address_type):
    """Only the address itself is in the config file."""

    def scenario(state, bluez):
        bluez.add_device(address_type=address_type)
        bluez.change(ManufacturerData=manufacturer_data())
        assert state.received == [(ROOM, PAYLOAD, -60)]

    replay(scenario)


def test_data_waits_for_a_missing_signal_strength(replay):
    def scenario(state, bluez):
        bluez.add_device()
        bluez.change(removed=["RSSI"])
        bluez.change(ManufacturerData=manufacturer_data())
        assert state.received == []
        bluez.change(RSSI=signal(-65))
        bluez.change(RSSI=signal(-66))
        assert state.received == [(ROOM, PAYLOAD, -65)]

    replay(scenario)


def test_device_that_bluez_removed_and_found_again_counts_as_new(replay):
    def scenario(state, bluez):
        bluez.add_device()
        assert DEVICE in bluez.scanner.seen_devices
        bluez.remove_device()
        assert DEVICE not in bluez.scanner.seen_devices  # bleak's callback has run
        assert state.received == []
        bluez.add_device(rssi=-80)
        assert state.received == [(ROOM, PAYLOAD, -80)]

    replay(scenario)


def test_flood_of_imitated_sensors_needs_no_memory(monkeypatch):
    """Through the real code of bleak and the real collector. BlueZ forgets old devices itself."""
    elapsed = 0.0
    lines = []
    collector = Collector([BEDROOM], output=lines.append, monotonic=lambda: elapsed)
    bluez = ReplayManager()
    install(bluez, monkeypatch.setattr)
    used_memory = []
    false_payload = encode(35.0, 95.0, 100)

    async def main():
        nonlocal elapsed
        async with bluetooth.bluetooth_source(collector, monotonic=lambda: elapsed):
            bluez.add_device()
            for number in range(1, 12_001):  # the first 2000 fill the caches of the libraries
                fake = address(0)[:9] + f"01:{number >> 8:02X}:{number & 255:02X}"
                bluez.add_device(device=f"{DEVICE}_{number}", address=fake, payload=false_payload)
                if number > 20:
                    bluez.remove_device(f"{DEVICE}_{number - 20}")
                if number % 20 == 0:  # every 2 seconds
                    elapsed += 2
                    bluez.change(ManufacturerData=manufacturer_data())
                    collector.tick()
                if number in (2000, 12_000):
                    gc.collect()
                    used_memory.append(tracemalloc.get_traced_memory()[0])

    tracemalloc.start()
    try:
        asyncio.run(main())
    finally:
        tracemalloc.stop()
    before, after = used_memory
    assert after - before < 50_000  # bytes. The 10,000 addresses alone would need far more
    readings = [json.loads(line) for line in lines]
    assert len(readings) == 1200 / 60
    assert {(line["temperature"], line["humidity"]) for line in readings} == {(20.5, 14.9)}


def test_bluez_is_told_to_report_unchanged_advertisements(replay):
    def scenario(state, bluez):
        assert bluez.filters == {"Transport": "le", "DuplicateData": True}

    replay(scenario)
