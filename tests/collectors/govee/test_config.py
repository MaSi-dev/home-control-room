import json
import re
from pathlib import Path

import pytest
from support.sensors import address

from home_control_room.collectors.govee.config import ConfigError, SensorConfig, load_sensors

EXAMPLE = Path(__file__).parents[3] / "config.example.yaml"
ADDRESS = address(1)


def sensor(room="bedroom", number=1, *, at=None):
    """Return the entry of a sensor as it appears in the file. JSON is also valid YAML."""
    return json.dumps({"room": room, "address": at or address(number)})


BEDROOM = sensor()
BATHROOM = sensor("bathroom", 2)


def test_example_config_needs_only_the_real_addresses(tmp_path):
    with pytest.raises(ConfigError, match="still has the address of an example"):
        load_sensors(EXAMPLE)
    path = tmp_path / "config.yaml"
    example = EXAMPLE.read_text(encoding="utf-8")
    path.write_text(example.replace("00:00:5E:00:53:0", address(0)[:-1]), encoding="utf-8")
    assert load_sensors(path) == [
        SensorConfig("GVH5075_AB12", address(1), "bedroom"),
        SensorConfig("GVH5075_CD34", address(2), "living_room"),
        SensorConfig("GVH5075_EF56", address(3), "bathroom"),
    ]


def test_missing_file(tmp_path):
    path = tmp_path / "config.local.yaml"
    with pytest.raises(ConfigError) as error:
        load_sensors(path)
    assert f"install -m 600 config.example.yaml {path}," in str(error.value)


def test_readme_creates_a_config_file_that_only_its_owner_can_read():
    text = EXAMPLE.with_name("README.md").read_text(encoding="utf-8")
    commands = [line.strip() for line in text.splitlines() if " config.example.yaml " in line]
    assert commands
    for command in commands:
        assert command.startswith("install -m 600 config.example.yaml config.local.yaml")


@pytest.mark.parametrize(
    ("sensors", "message"),
    [
        ("{}", "at least one sensor"),
        ("[AB12]", "at least one sensor"),
        (f"{{1234: {BEDROOM}}}", "put its name in quotes"),
        (f"{{B12: {BEDROOM}}}", "at least 4 characters"),
        (f"{{'AB12 ': {BEDROOM}}}", "no spaces"),
        (f"{{AB12: {sensor(None)}}}", "needs a room"),
        (f"{{AB12: {sensor(' ')}}}", "needs a room"),
        (f"{{AB12: {sensor(5)}}}", "needs a room"),
        (f"{{AB12: {BEDROOM}, CD34: {sensor('bedroom', 2)}}}", "more than once"),
        (f"{{AB12: {BEDROOM}, AB12: {BATHROOM}}}", "line 2: this entry is listed twice"),
        (f"{{AB12: {BEDROOM}, 'AB12': {BATHROOM}}}", "line 2: this entry is listed twice"),
        ("{AB12: {room: a, room: b}}", "line 2: this entry is listed twice"),
        (f"{{<<: {{AB12: {BEDROOM}, AB12: {BATHROOM}}}}}", "<< is not supported"),
        (f"{{AB12: {BEDROOM}, <<: {{CD34: {BATHROOM}}}}}", "<< is not supported"),
        (f"{{AB12: {BEDROOM}, !!str {{=: AB12}}: {BATHROOM}}}", "line 2: only plain text"),
        (f"{{AB12: {BEDROOM}, [AB12]: {BATHROOM}}}", "line 2: only plain text"),
        (f"{{AB12: {sensor('bed\nroom')}}}", "line break"),
        (f"{{AB12: {sensor('bed\x1broom')}}}", "control character"),
        (f"{{AB12: {BEDROOM}, GVH5075_AB12: {BATHROOM}}}", "match the same sensor"),
        (f"{{AB12: {sensor('x' * 101)}}}", "longer than 100 characters"),
        # Since the protection against imitated sensors.
        ("{AB12: bedroom}", "sensor 1 in the list has no Bluetooth address.*README"),
        ("{AB12: }", "has no Bluetooth address"),
        (f"{{AB12: {BEDROOM}, CD34: bathroom}}", "sensor 2 in the list has no Bluetooth address"),
        ("{AB12: {room: bedroom}}", "needs an address"),
        ("{AB12: {room: bedroom, address: }}", "needs an address"),
        ("{AB12: {room: bedroom, address: 12:34:56}}", "its address in quotes"),
        ("{AB12: {room: bedroom, adress: AB12}}", "only room and address are allowed"),
        ("{AB12: {room: bedroom, address: AB12}}", "must look like 00:00:5E:00:53:01"),
        (f"{{AB12: {sensor(at=ADDRESS + ':AB')}}}", "must look like"),
        (f"{{AB12: {sensor(at=ADDRESS[:-1])}}}", "must look like"),
        (f"{{AB12: {sensor(at=ADDRESS[:-1] + 'G')}}}", "must look like"),
        (f"{{AB12: {sensor(at=ADDRESS + chr(10))}}}", "must look like"),
        (f"{{AB12: {sensor(at=ADDRESS.replace(':', '-'))}}}", "must look like"),
        (f"{{AB12: {sensor(at='00:00:5e:00:53:7f')}}}", "address of an example.*README"),
        (
            f"{{AB12: {BEDROOM}, CD34: {sensor('bathroom')}}}",
            "bedroom' and 'bathroom' are the same",
        ),
    ],
)
def test_invalid_sensors(tmp_path, sensors, message):
    path = tmp_path / "config.yaml"
    path.write_text(f"govee:\n  sensors: {sensors}\n", encoding="utf-8")
    with pytest.raises(ConfigError, match=message) as error:
        load_sensors(path)
    text = str(error.value).replace(str(path), "")  # pytest puts the parameters in the path
    text = text.replace("like 00:00:5E:00:53:01", "")  # not from the file
    private = f"B12|1234|{ADDRESS[:8]}|00:5E|12:34"
    assert not re.search(private, text, re.IGNORECASE), "it must not name sensors or addresses"
    assert error.value.__suppress_context__ or error.value.__context__ is None


@pytest.mark.parametrize(
    "room",
    [
        ADDRESS,
        ADDRESS.lower(),
        *(
            ADDRESS.replace(":", separator)
            for separator in ("-", "_", ".", " ", "", " : ", "\u2013")
        ),
        ADDRESS.replace(":", "")[:4] + "." + ADDRESS.replace(":", "")[4:],
        f"bedroom {address(9)}",  # also the address of another device
        f"dev_{address(9).replace(':', '_')}",
        "GVH5075_CD34",
        "gvh5075 cd34",
        "bathroom (CD34)",
        "ab12",
        "GVH5075_9999",  # not configured
        "GVH5075",
        f"{ADDRESS}\n",
    ],
)
def test_room_with_an_address_or_sensor_name_is_refused(tmp_path, room):
    path = tmp_path / "config.yaml"
    for entries in (
        f"{{GVH5075_AB12: {sensor(room, 1)}, CD34: {BATHROOM}}}",
        f"{{CD34: {BATHROOM}, GVH5075_AB12: {sensor(room, 1)}}}",
        # Other mistakes at the same time must not show the room either.
        f"{{GVH5075_AB12: {sensor(room, 1)}, CD34: {sensor(room, 2)}}}",
        f"{{CD34: {sensor(room, 1)}, GVH5075_AB12: {sensor(room, 1)}}}",
        f"{{AB12: {sensor(room, 1)}, GVH5075_AB12: {BATHROOM}, CD34: {BATHROOM}}}",
    ):
        path.write_text(f"govee: {{sensors: {entries}}}", encoding="utf-8")
        with pytest.raises(ConfigError, match=r"sensor \d in the list: its room") as error:
            load_sensors(path)
        assert room.strip().lower() not in str(error.value).lower()


@pytest.mark.parametrize(
    "room", ["Bad 2", "cafe", "facade 1", "2. Etage, 2. Tür links", "Room 12345", "GVH"]
)
def test_other_rooms_are_not_taken_for_an_address(tmp_path, room):
    path = tmp_path / "config.yaml"
    path.write_text(f"govee: {{sensors: {{AB12: {sensor(room)}}}}}", encoding="utf-8")
    assert load_sensors(path)[0].room == room


def test_address_may_be_written_in_small_letters(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(
        f"govee: {{sensors: {{AB12: {sensor(at=address(0xAB).lower())}}}}}", encoding="utf-8"
    )
    assert load_sensors(path) == [SensorConfig("AB12", address(0xAB), "bedroom")]
    path.write_text(
        f"govee: {{sensors: {{AB12: {sensor('a', 0xAB)}, "
        f"CD34: {sensor('b', at=address(0xAB).lower())}}}}}",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="are the same"):
        load_sensors(path)


def test_a_sensor_never_shows_its_name_or_address():
    sensor = SensorConfig("GVH5075_AB12", ADDRESS, "bedroom")
    assert f"{sensor} {sensor!r} {[sensor]}".count("SensorConfig(room='bedroom')") == 3


@pytest.mark.parametrize(
    "broken", ['"AB12: bedroom', "AB12: [bedroom", "AB12: *AB12", "AB12: !AB12 x"]
)
def test_yaml_errors_give_the_line_but_not_its_content(tmp_path, broken):
    path = tmp_path / "config.yaml"
    path.write_text(f"govee:\n  sensors:\n    {broken}\n", encoding="utf-8")
    with pytest.raises(ConfigError, match=r"not valid YAML, line \d") as error:
        load_sensors(path)
    assert "AB12" not in str(error.value).replace(str(path), "")


@pytest.mark.parametrize(
    ("sensors", "kind"),
    [
        ("{!!int AB12: bedroom}", "ValueError"),
        ("{!!float AB12: bedroom}", "ValueError"),
        ("{!!bool GVH5075_AB12: bedroom}", "KeyError"),
        ("{!!timestamp AB12: bedroom}", "AttributeError"),
    ],
)
def test_explicit_yaml_types_give_the_error_type_but_not_the_value(tmp_path, sensors, kind):
    path = tmp_path / "config.yaml"
    path.write_text(f"govee: {{sensors: {sensors}}}", encoding="utf-8")
    with pytest.raises(ConfigError) as error:
        load_sensors(path)
    text = str(error.value).replace(str(path), "")
    assert f"cannot be read ({kind})" in text
    assert "config.example.yaml" in text  # what to do next
    assert "AB12" not in text.upper()


def test_yaml_error_without_a_line_number(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("AB12: \x07", encoding="utf-8")
    with pytest.raises(ConfigError, match=r"is not valid YAML$"):
        load_sensors(path)


def test_unreadable_files_are_explained(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_bytes("# Küche AB12".encode("latin-1"))
    with pytest.raises(ConfigError, match="Save it as UTF-8"):
        load_sensors(path)
    with pytest.raises(ConfigError, match="cannot read"):
        load_sensors(tmp_path)


def test_room_names_may_contain_umlauts_and_spaces(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(
        f"govee: {{sensors: {{AB12: {{room: Große Küche, address: '{ADDRESS}'}}}}}}",
        encoding="utf-8",
    )
    assert load_sensors(path) == [SensorConfig("AB12", ADDRESS, "Große Küche")]


@pytest.mark.parametrize(
    "content",
    [
        "govee:\n  sensors: {AB12: bedroom}\n  sensors: {CD34: bathroom}\n",
        "govee: {sensors: {AB12: bedroom}}\n\ngovee: {sensors: {CD34: bathroom}}\n",
    ],
)
def test_repeated_sections_are_rejected(tmp_path, content):
    path = tmp_path / "config.yaml"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ConfigError, match="line 3: this entry is listed twice"):
        load_sensors(path)


@pytest.mark.parametrize("content", ["", "text", "govee:", "govee: [", "? [a]\n: b", "other: {}"])
def test_invalid_file(tmp_path, content):
    path = tmp_path / "config.yaml"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ConfigError):
        load_sensors(path)
