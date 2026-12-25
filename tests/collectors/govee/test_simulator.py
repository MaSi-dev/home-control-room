import asyncio
import functools
import json
import random

import pytest

from home_control_room.collectors.govee.collector import Collector, run
from home_control_room.collectors.govee.decoder import Reading, decode
from home_control_room.collectors.govee.simulator import (
    SIMULATED_SENSORS,
    Imitator,
    encode,
    simulated_sensors,
    simulated_source,
)


@pytest.mark.parametrize(
    "reading", [Reading(20.5, 14.9, 100), Reading(-5.3, 48.4, 75), Reading(0.0, 99.9, 1)]
)
def test_encode_is_the_reverse_of_decode(reading):
    assert decode(encode(reading.temperature, reading.humidity, reading.battery)) == reading


def test_values_stay_realistic_for_a_day():
    rng = random.Random(1)  # noqa: S311 - fixed seed for a repeatable test
    readings = {}

    class Receiver:
        def identify(self, name, address):
            return next(s.room for s in SIMULATED_SENSORS if s.address == address)

        def handle(self, room, payload, rssi):
            readings.setdefault(room, []).append(decode(payload))
            assert -100 < rssi < -30

    for sensor in simulated_sensors():
        for _ in range(24 * 60 * 30):  # one advertisement every 2 seconds
            sensor.advertise(rng, Receiver())

    assert set(readings) == {"bedroom", "living_room", "bathroom"}
    for values in readings.values():
        assert all(15 < value.temperature < 26 for value in values)
        assert all(35 < value.humidity < 95 for value in values)
    # The bathroom has showers, the bedroom does not.
    assert max(value.humidity for value in readings["bathroom"]) > 75
    assert max(value.humidity for value in readings["bedroom"]) < 60


def test_attack_on_the_first_room(caplog):
    """The room gets only its own values, and the collector reports both kinds of imitation."""
    rng = random.Random(1)  # noqa: S311 - fixed seed for a repeatable test
    elapsed = 0.0
    lines, rejections = [], []
    collector = Collector(
        SIMULATED_SENSORS,
        output=lambda line: lines.append(json.loads(line)),
        send_rejection=lambda line: rejections.append(json.loads(line)) or True,
        monotonic=lambda: elapsed,
    )
    sensors = simulated_sensors()
    imitator = Imitator(sensors[0])
    while elapsed < 3600:
        elapsed += 2
        for sensor in sensors:
            sensor.advertise(rng, collector)
        imitator.advertise(collector)
        collector.tick()

    assert {line["room"] for line in lines} == {"bedroom", "living_room", "bathroom"}
    assert len(lines) == 3 * 60
    assert all(line["humidity"] < 60 for line in lines if line["room"] == "bedroom")
    assert {rejection["room"] for rejection in rejections} == {"bedroom"}
    assert {rejection["reason"] for rejection in rejections} == {"address", "jump"}
    assert len(rejections) <= 60
    assert len(caplog.messages) == 2


def test_failure_in_the_simulation_ends_the_run():
    found_by_check = []

    class Broken:
        def identify(self, name, address):
            raise RuntimeError("broken")

    async def scenario():
        async with simulated_source(Broken()) as check:
            await asyncio.sleep(0.01)
            try:
                check()
            except RuntimeError as error:
                found_by_check.append(str(error))

    with pytest.raises(RuntimeError, match="broken"):
        asyncio.run(scenario())
    assert found_by_check == ["broken"]


def test_full_simulated_run():
    lines = []

    async def scenario():
        done = asyncio.Event()

        def output(line):
            lines.append(json.loads(line))
            if len(lines) == 6:
                done.set()

        collector = Collector(SIMULATED_SENSORS, output=output, report_interval=0.05)
        source = functools.partial(simulated_source, interval=0.005)
        task = asyncio.create_task(run(collector, source, tick_interval=0.01))
        async with asyncio.timeout(10):
            await done.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        # The simulation task must be stopped too.
        assert asyncio.all_tasks() == {asyncio.current_task()}

    asyncio.run(scenario())
    assert {line["room"] for line in lines} == {"bedroom", "living_room", "bathroom"}
