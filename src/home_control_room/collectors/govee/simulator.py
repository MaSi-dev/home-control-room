"""Simulated sensors in three rooms, for use without a Pi or Bluetooth."""

import asyncio
import contextlib
import random
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from home_control_room.collectors.govee.collector import AdvertisementHandler, SourceCheck

ADVERTISING_INTERVAL = 2.0  # seconds

# The bathroom gets a shower about every 3 hours, for about 10 minutes.
_SHOWER_CHANCE = ADVERTISING_INTERVAL / (3 * 3600)
_SHOWER_STEPS = int(600 / ADVERTISING_INTERVAL)
_SHOWER_HUMIDITY = 85.0


def encode(temperature: float, humidity: float, battery: int) -> bytes:
    """Build the manufacturer data of an H5075. This is the reverse of `decode`."""
    tenths = round(temperature * 10)
    number = abs(tenths) * 1000 + round(humidity * 10)
    if tenths < 0:
        number |= 0x800000
    return bytes([0, *number.to_bytes(3, "big"), battery, 0])


@dataclass
class SimulatedSensor:
    """A sensor whose values drift slowly around the typical values of its room."""

    name: str
    room: str
    typical_temperature: float
    typical_humidity: float
    battery: int
    typical_rssi: int
    has_shower: bool = False

    def __post_init__(self) -> None:
        self._temperature = self.typical_temperature
        self._humidity = self.typical_humidity
        self._shower_steps_left = 0

    def advertise(self, rng: random.Random, handler: AdvertisementHandler) -> None:
        """Move the values one step and send one advertisement."""
        if self._shower_steps_left:
            self._shower_steps_left -= 1
        elif self.has_shower and rng.random() < _SHOWER_CHANCE:
            self._shower_steps_left = _SHOWER_STEPS
        target_humidity = _SHOWER_HUMIDITY if self._shower_steps_left else self.typical_humidity

        self._temperature += 0.002 * (self.typical_temperature - self._temperature)
        self._temperature += rng.gauss(0, 0.01)
        self._humidity += 0.008 * (target_humidity - self._humidity)
        self._humidity += rng.gauss(0, 0.05)
        self._humidity = min(max(self._humidity, 0.0), 99.9)

        payload = encode(self._temperature, self._humidity, self.battery)
        handler(self.name, payload, round(rng.gauss(self.typical_rssi, 3)))


def simulated_sensors() -> list[SimulatedSensor]:
    """Return new sensors for three rooms. All names and values are invented."""
    return [
        SimulatedSensor("GVH5075_AB12", "bedroom", 18.5, 52.0, 100, -58),
        SimulatedSensor("GVH5075_CD34", "living_room", 21.5, 45.0, 87, -66),
        SimulatedSensor("GVH5075_EF56", "bathroom", 22.5, 58.0, 64, -74, has_shower=True),
    ]


SIMULATED_ROOMS = {sensor.name: sensor.room for sensor in simulated_sensors()}


@asynccontextmanager
async def simulated_source(
    handler: AdvertisementHandler, *, interval: float = ADVERTISING_INTERVAL
) -> AsyncIterator[SourceCheck]:
    """Send advertisements from all simulated sensors in the background."""
    rng = random.Random()  # noqa: S311 - not used for security
    sensors = simulated_sensors()

    async def advertise() -> None:
        while True:
            for sensor in sensors:
                sensor.advertise(rng, handler)
            await asyncio.sleep(interval)

    task = asyncio.create_task(advertise())

    def check() -> None:
        if task.done():
            task.result()

    try:
        yield check
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
