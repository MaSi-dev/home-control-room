import asyncio
import functools
import json
import random

import pytest

from home_control_room.collectors.govee.collector import Collector, run
from home_control_room.collectors.govee.decoder import Reading, decode
from home_control_room.collectors.govee.simulator import (
    SIMULATED_ROOMS,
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

    def handler(name, payload, rssi):
        readings.setdefault(SIMULATED_ROOMS[name], []).append(decode(payload))
        assert -100 < rssi < -30

    for sensor in simulated_sensors():
        for _ in range(24 * 60 * 30):  # one advertisement every 2 seconds
            sensor.advertise(rng, handler)

    assert set(readings) == {"bedroom", "living_room", "bathroom"}
    for values in readings.values():
        assert all(15 < value.temperature < 26 for value in values)
        assert all(35 < value.humidity < 95 for value in values)
    # The bathroom has showers, the bedroom does not.
    assert max(value.humidity for value in readings["bathroom"]) > 75
    assert max(value.humidity for value in readings["bedroom"]) < 60


def test_failure_in_the_simulation_ends_the_run():
    found_by_check = []

    def broken(*values):
        raise RuntimeError("broken")

    async def scenario():
        async with simulated_source(broken) as check:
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

        collector = Collector(SIMULATED_ROOMS, output=output, report_interval=0.05)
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
