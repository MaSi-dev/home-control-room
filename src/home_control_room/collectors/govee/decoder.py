"""Decode the manufacturer data that a Govee H5075 broadcasts.

The 6-byte format was checked against the open-source govee-ble library:
https://github.com/Bluetooth-Devices/govee-ble/blob/main/src/govee_ble/parser.py

    byte 0     not used here
    bytes 1-3  big-endian number; highest bit set = temperature below zero
    byte 4     lower 7 bits = battery percentage; highest bit = sensor error
    byte 5     not used here
"""

from dataclasses import dataclass

GOVEE_COMPANY_ID = 0xEC88

PAYLOAD_LENGTH = 6
# Our own plausibility limits for a home, not the measuring range of the sensor.
MIN_TEMPERATURE = -20.0
MAX_TEMPERATURE = 60.0

_NEGATIVE_FLAG = 0x800000
_ERROR_FLAG = 0x80


class DecodeError(ValueError):
    """The data is not a valid H5075 reading."""


@dataclass(frozen=True, slots=True)
class Reading:
    temperature: float  # °C
    humidity: float  # % relative humidity
    battery: int  # %


def decode(payload: bytes) -> Reading:
    """Decode the data sent with company ID 0xEC88, without the ID itself."""
    if len(payload) != PAYLOAD_LENGTH:
        raise DecodeError(f"expected {PAYLOAD_LENGTH} bytes, got {len(payload)}")
    if payload[4] & _ERROR_FLAG:
        raise DecodeError("the sensor reports an error")

    number = int.from_bytes(payload[1:4], "big")
    magnitude = number & ~_NEGATIVE_FLAG
    tenths = magnitude // 1000
    if number & _NEGATIVE_FLAG:
        tenths = -tenths  # negate the integer, so that zero never becomes -0.0

    temperature = tenths / 10
    humidity = (magnitude % 1000) / 10
    battery = payload[4]

    if not MIN_TEMPERATURE <= temperature <= MAX_TEMPERATURE:
        raise DecodeError(f"temperature out of range: {temperature} °C")
    if battery > 100:
        raise DecodeError(f"battery out of range: {battery} %")
    return Reading(temperature, humidity, battery)
