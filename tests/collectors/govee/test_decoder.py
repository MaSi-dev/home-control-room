import pytest

from home_control_room.collectors.govee.decoder import DecodeError, Reading, decode


def test_known_example():
    assert decode(bytes.fromhex("0003215D6400")) == Reading(20.5, 14.9, 100)


def test_negative_temperature():
    # 0x80D0EC = negative flag + 53484 -> -5.3 °C and 48.4 %
    assert decode(bytes.fromhex("0080D0EC4B00")) == Reading(-5.3, 48.4, 75)


def test_zero_with_negative_flag_is_plain_zero():
    # -0.0 == 0.0 in Python, so compare the text that would appear in the JSON output.
    assert str(decode(bytes.fromhex("008001F46400")).temperature) == "0.0"


@pytest.mark.parametrize(
    ("tenths", "valid"), [(-200, True), (-201, False), (600, True), (601, False)]
)
def test_temperature_limits(tenths, valid):
    number = abs(tenths) * 1000 | (0x800000 if tenths < 0 else 0)
    payload = bytes([0, *number.to_bytes(3, "big"), 50, 0])
    if valid:
        assert decode(payload).temperature == tenths / 10
    else:
        with pytest.raises(DecodeError, match="temperature"):
            decode(payload)


@pytest.mark.parametrize("battery", [0, 1, 100])
def test_battery_limits(battery):
    assert decode(bytes([0, 0x03, 0x21, 0x5D, battery, 0])).battery == battery


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ("", "wrong length"),
        ("0003215D64", "wrong length"),
        ("0003215D640000", "wrong length"),
        ("0003215DE400", "the sensor reports an error"),
        ("0003215D6500", "the battery level is out of range"),
        ("00FFFFFF6400", "the temperature is out of range"),
    ],
)
def test_invalid_data(payload, message):
    with pytest.raises(DecodeError) as error:
        decode(bytes.fromhex(payload))
    assert str(error.value) == message  # exactly, because the values must not get into the log
