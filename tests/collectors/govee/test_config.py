import re
from pathlib import Path

import pytest

from home_control_room.collectors.govee.config import ConfigError, load_sensors

EXAMPLE = Path(__file__).parents[3] / "config.example.yaml"


def test_example_config_is_valid():
    assert load_sensors(EXAMPLE) == {
        "GVH5075_AB12": "bedroom",
        "GVH5075_CD34": "living_room",
        "GVH5075_EF56": "bathroom",
    }


def test_missing_file(tmp_path):
    with pytest.raises(ConfigError, match=r"config\.example\.yaml"):
        load_sensors(tmp_path / "config.local.yaml")


@pytest.mark.parametrize(
    ("sensors", "message"),
    [
        ("{}", "at least one sensor"),
        ("[AB12]", "at least one sensor"),
        ("{1234: bedroom}", "in quotes"),
        ("{B12: bedroom}", "at least 4 characters"),
        ("{'AB12 ': bedroom}", "no spaces"),
        ("{AB12: }", "needs a room"),
        ("{AB12: ' '}", "needs a room"),
        ("{AB12: bedroom, CD34: bedroom}", "more than once"),
        ("{AB12: bedroom, AB12: bathroom}", "line 2: this entry is listed twice"),
        ("{AB12: bedroom, 'AB12': bathroom}", "line 2: this entry is listed twice"),
        ("{<<: {AB12: bedroom, AB12: bathroom}}", "<< is not supported"),
        ("{AB12: bedroom, <<: {CD34: bathroom}}", "<< is not supported"),
        ("{AB12: bedroom, !!str {=: AB12}: bathroom}", "line 2: only plain text"),
        ("{AB12: bedroom, [AB12]: bathroom}", "line 2: only plain text"),
        ('{AB12: "bed\\nroom"}', "line break"),
        ('{AB12: "bed\\eroom"}', "control character"),
        ("{AB12: bedroom, GVH5075_AB12: bathroom}", "match the same sensor"),
        (f"{{AB12: {'x' * 101}}}", "longer than 100 characters"),
    ],
)
def test_invalid_sensors(tmp_path, sensors, message):
    path = tmp_path / "config.yaml"
    path.write_text(f"govee:\n  sensors: {sensors}\n", encoding="utf-8")
    with pytest.raises(ConfigError, match=message) as error:
        load_sensors(path)
    text = str(error.value).replace(str(path), "")  # pytest puts the parameters in the path
    assert not re.search("B12|1234", text), "error messages must not name sensors"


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
    path.write_text("govee: {sensors: {AB12: Große Küche}}", encoding="utf-8")
    assert load_sensors(path) == {"AB12": "Große Küche"}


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
