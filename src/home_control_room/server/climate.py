"""Calculate the water in the air of a room, and estimate the risk of mould.

This only calculates. The formulas, their sources and the limits of the estimate are in
docs/decisions/0011-mould-risk.md. Temperatures are in °C, and humidity is relative, in %.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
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

# Mould needs time, so the estimate looks at a whole day. Less than half of it is not enough.
MIN_HOURS = 12

# The humidity directly at the wall, %
_MEDIUM_FROM = 70
_HIGH_FROM = 80

# So many hours with `_HIGH_FROM` or more are enough, also when the rest of the day is dry.
# Otherwise the average would hide them.
_MEDIUM_HOURS = 6
_HIGH_HOURS = 12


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


def surface_humidity(temperature: float, humidity: float) -> float:
    """Return the humidity directly at the assumed cold spot of a room with this air, in %."""
    # The spot is never warmer than the room.
    spot = temperature - (1 - _SPOT) * max(temperature - _OUTSIDE, 0)
    # With more than 100 %, water settles on the wall, and the air there stays at 100 %.
    return min(100 * vapour_pressure(temperature, humidity) / saturation_pressure(spot), 100)


@dataclass(frozen=True, slots=True)
class Estimate:
    surface_humidity: int  # the average, in whole %
    damp_hours: int
    mould_risk: MouldRisk


def estimate(hours: Sequence[tuple[float, float]]) -> Estimate | None:
    """Estimate the risk of mould, or return None if there are not enough hours.

    `hours` has the average temperature and humidity of each hour of the last day with readings.
    Each hour counts the same.
    """
    if len(hours) < MIN_HOURS:
        return None
    # Each hour alone. Warm hours and cold hours mixed would give a value that no hour had.
    surfaces = [surface_humidity(temperature, humidity) for temperature, humidity in hours]
    average = round(fmean(surfaces))
    # Rounded like the average, so an average of 80 % never comes with 0 damp hours.
    damp_hours = sum(round(surface) >= _HIGH_FROM for surface in surfaces)
    return Estimate(average, damp_hours, mould_risk(average, damp_hours))


def mould_risk(average: int, damp_hours: int) -> MouldRisk:
    """Return the risk for the humidity directly at the wall."""
    if average >= _HIGH_FROM or damp_hours >= _HIGH_HOURS:
        return MouldRisk.HIGH
    if average >= _MEDIUM_FROM or damp_hours >= _MEDIUM_HOURS:
        return MouldRisk.MEDIUM
    return MouldRisk.LOW
