"""What the answers of the gateway mean. It uses numbers instead of names.

9001  name             9019  1 if the gateway can reach the device
3311  list of lamps in this device, usually one:  5850  1 is on    5851  brightness, 0 to 254
"""

from collections.abc import Mapping
from dataclasses import dataclass

NAME, IS_REACHABLE, LAMPS, IS_ON, BRIGHTNESS = "9001", "9019", "3311", "5850", "5851"
FULL = 254


@dataclass(frozen=True, slots=True)
class LightState:
    is_reachable: bool
    is_on: bool | None  # None: not known, because the gateway cannot reach the lamp
    brightness: int | None  # %, only for a lamp that is on and can be dimmed


def is_light(device: Mapping[str, object]) -> bool:
    return _lamp(device) is not None


def read_state(device: Mapping[str, object]) -> LightState | None:
    """Return the state of a lamp, or None if the answer does not say it clearly."""
    lamp = _lamp(device)
    is_reachable = _switch(device.get(IS_REACHABLE))
    if lamp is None or is_reachable is None:
        return None
    if not is_reachable:
        # The gateway still has the last values, for hours or days. They say nothing about now.
        return LightState(is_reachable=False, is_on=None, brightness=None)
    is_on = _switch(lamp.get(IS_ON))
    if is_on is None:
        return None
    return LightState(True, is_on, _percent(lamp.get(BRIGHTNESS)) if is_on else None)


def _lamp(device: Mapping[str, object]) -> Mapping[str, object] | None:
    lamps = device.get(LAMPS)
    if isinstance(lamps, list) and lamps and isinstance(lamps[0], Mapping):
        return lamps[0]
    return None


def _switch(value: object) -> bool | None:
    # Python counts True and False as numbers, too.
    return bool(value) if type(value) is int and value in (0, 1) else None


def _percent(value: object) -> int | None:
    if type(value) is not int or not 1 <= value <= FULL:
        return None
    return max(round(100 * value / FULL), 1)  # a lamp that is on never has 0 %
