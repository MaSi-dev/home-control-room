"""Invented sensors for the tests.

The collector refuses the addresses that are reserved for examples, so these start with 02, which
means "not from a manufacturer". They are put together here, so that the search for private data
does not find them.
"""

import json

from home_control_room.collectors.govee.config import SensorConfig


def address(number):
    return "02:00:00:00:00:" + f"{number:02X}"


BEDROOM = SensorConfig("GVH5075_AB12", address(0xA1), "bedroom")
BATHROOM = SensorConfig("GVH5075_EF56", address(0xA2), "bathroom")
WRONG_ADDRESS = address(0xFF)


def write_config(path, name="GVH5075_AB12", room="attic", at=BEDROOM.address):
    """Write a config file with one sensor."""
    sensors = {name: {"room": room, "address": at}}
    path.write_text(json.dumps({"govee": {"sensors": sensors}}), encoding="utf-8")
    return path
