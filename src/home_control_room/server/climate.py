"""Calculate the water in the air of a room, and estimate the risk of mould.

This only calculates. The formulas, their sources and the limits of the estimate are in
docs/decisions/0011-mould-risk.md. Temperatures are in °C, and humidity is relative, in %.
"""

import math
from collections.abc import Sequence
from enum import StrEnum
from statistics import fmean

# The Magnus formula with the numbers of Alduchov and Eskridge (1996), for the air over water. From
# -40 to 50 °C, its error is below 0.4 %.
_A = 6.1094  # hPa
_B = 17.625
_C = 243.04  # °C
_VAPOUR = 216.679  # g K / (m³ hPa), from the gas constant of water vapour
_KELVIN = 273.15

# Nobody measures the wall. So this assumes a cold spot as in the corner of a building that just
# fulfils DIN 4108-2, on a mild winter day: 70 % of the way from the outside to the room.
_SPOT = 0.70
_OUTSIDE = 5.0  # °C

# Mould needs time, so the estimate is the average of a day. Less than half of it is not enough.
MIN_HOURS = 12

# The humidity directly at the wall, %
_MEDIUM_FROM = 70
_HIGH_FROM = 80


class MouldRisk(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


def saturation_pressure(temperature: float) -> float:
    """Return the highest possible vapour pressure at this temperature, in hPa."""
    return _A * math.exp(_B * temperature / (_C + temperature))


def vapour_pressure(temperature: float, humidity: float) -> float:
    """Return the part of the water vapour in the air pressure, in hPa."""
    return humidity / 100 * saturation_pressure(temperature)


def dew_point(temperature: float, humidity: float) -> float | None:
    """Return the temperature at which this air becomes wet, in °C.

    Below 0 °C, this is the value over liquid water, as weather services use it. Frost already forms
    a little above it. Air with 0 % contains no water, so it has no dew point.
    """
    if humidity <= 0:
        return None
    logarithm = math.log(vapour_pressure(temperature, humidity) / _A)
    return _C * logarithm / (_B - logarithm)


def absolute_humidity(temperature: float, humidity: float) -> float:
    """Return the water in one cubic metre of this air, in g."""
    return _VAPOUR * vapour_pressure(temperature, humidity) / (temperature + _KELVIN)


def surface_humidity(hours: Sequence[tuple[float, float]]) -> int | None:
    """Return the humidity directly at the assumed cold spot, in whole %, or None.

    `hours` has the average temperature and humidity of each hour of the last day with readings.
    Each hour counts the same. The water in the air is averaged, and not the relative humidity,
    because this also changes when only the temperature does.
    """
    if len(hours) < MIN_HOURS:
        return None
    pressure = fmean(vapour_pressure(temperature, humidity) for temperature, humidity in hours)
    room = fmean(temperature for temperature, _ in hours)
    # The spot is never warmer than the room.
    spot = room - (1 - _SPOT) * max(room - _OUTSIDE, 0)
    # With more than 100 %, water settles on the wall, and the air there stays at 100 %.
    return min(round(100 * pressure / saturation_pressure(spot)), 100)


def mould_risk(surface: int) -> MouldRisk:
    """Return the risk at this humidity directly at the wall."""
    if surface >= _HIGH_FROM:
        return MouldRisk.HIGH
    if surface >= _MEDIUM_FROM:
        return MouldRisk.MEDIUM
    return MouldRisk.LOW
