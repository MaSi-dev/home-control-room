import json
import stat
from dataclasses import replace

import pytest

from home_control_room.collectors.tradfri.settings import (
    ChosenLight,
    Settings,
    delete_other_keys,
    is_home_address,
    load,
    load_key,
    save,
    save_key,
)
from home_control_room.mqtt import SettingsError

IDENTITY = "hcr-0123456789abcdef"
OTHER = "hcr-00000000000000ff"
LIGHTS = {
    65537: ChosenLight("bedroom", "Bedside lamp", "Lamp"),
    65538: ChosenLight("bedroom", "Ceiling"),
}
SETTINGS = Settings("192.0.2.7", IDENTITY, LIGHTS)
KEY = "InventedKey12345"


def write(folder, **changes):
    save(folder, SETTINGS)
    document = json.loads((folder / "settings.json").read_text())
    (folder / "settings.json").unlink()
    (folder / "settings.json").write_text(json.dumps(document | changes))


def names(folder):
    return sorted(file.name for file in folder.iterdir())


def test_what_was_saved_is_loaded_again(tmp_path):
    save_key(tmp_path, IDENTITY, KEY)
    save(tmp_path, SETTINGS)
    assert load(tmp_path) == SETTINGS
    newer = replace(SETTINGS, lights={5: ChosenLight("küche", "Über dem Herd")})
    save(tmp_path, newer)
    assert load(tmp_path) == newer
    assert load_key(tmp_path, IDENTITY) == KEY
    assert names(tmp_path) == [f"{IDENTITY}.key", "settings.json"]


def test_only_the_owner_can_read_the_files(tmp_path):
    save_key(tmp_path, IDENTITY, KEY)
    save(tmp_path, SETTINGS)
    for file in tmp_path.iterdir():
        assert stat.S_IMODE(file.stat().st_mode) == 0o400


def test_the_key_is_only_in_its_own_file(tmp_path):
    save_key(tmp_path, IDENTITY, KEY)
    save(tmp_path, SETTINGS)
    assert KEY not in (tmp_path / "settings.json").read_text()


def test_the_keys_of_older_pairings_are_deleted(tmp_path):
    save_key(tmp_path, OTHER, KEY)
    save_key(tmp_path, IDENTITY, KEY)
    save(tmp_path, SETTINGS)
    assert names(tmp_path) == [f"{IDENTITY}.key", "settings.json"]
    delete_other_keys(tmp_path, None)
    assert names(tmp_path) == ["settings.json"]


def test_a_rest_of_an_interrupted_save_does_no_harm(tmp_path):
    (tmp_path / "settings.json.new").write_text("half")
    save(tmp_path, SETTINGS)
    assert load(tmp_path) == SETTINGS


def test_the_settings_do_not_show_private_values():
    for private in ("192.0.2.7", "hcr-", "bedroom", "65537"):
        assert private not in repr(SETTINGS)
    assert "Lamp" not in repr(ChosenLight("bedroom", "Bedside lamp", "Lamp"))


def test_without_a_pairing(tmp_path):
    with pytest.raises(SettingsError, match="there is no pairing"):
        load(tmp_path)
    with pytest.raises(SettingsError, match="cannot read the key") as error:
        load_key(tmp_path, IDENTITY)
    assert IDENTITY not in str(error.value)


def test_a_file_that_cannot_be_read(tmp_path):
    (tmp_path / "settings.json").mkdir()
    with pytest.raises(SettingsError, match="cannot read"):
        load(tmp_path)


@pytest.mark.parametrize(
    "key", ["", "short", "with a space in it", "line\nbreak1", "ä" * 16, "x" * 65]
)
def test_a_broken_key(tmp_path, key):
    save_key(tmp_path, IDENTITY, key)
    with pytest.raises(SettingsError, match="the key is not valid") as error:
        load_key(tmp_path, IDENTITY)
    assert not key or key not in str(error.value)


@pytest.mark.parametrize(
    "changes",
    [
        {"address": "8.8.8.8"},
        {"address": 5},
        {"identity": None},
        {"identity": "../../etc/passwd"},
        {"identity": "Client_identity"},
        {"extra": 1},
        {"lights": ["bedroom"]},
        {"lights": {"x": {"room": "bedroom", "name": "x"}}},
        {"lights": {"-1": {"room": "bedroom", "name": "x"}}},
        {"lights": {"1": {"room": "bedroom"}}},
        {"lights": {"1": {"room": 5, "name": "x"}}},
        {"lights": {"1": {"room": "bedroom", "name": ""}}},
        {"lights": {"1": {"room": "bedroom", "name": "00-00-5E-00-53-01"}}},
        {"lights": {"1": {"room": "GVH5075_AB12", "name": "x"}}},
        {"lights": {"1": {"room": "bedroom", "name": "x", "ikea_name": 5}}},
        {"lights": {n: {"room": "bedroom", "name": "x", "ikea_name": n} for n in "12"}},
    ],
)
def test_wrong_settings_are_an_error_that_quotes_nothing(tmp_path, changes):
    write(tmp_path, **changes)
    with pytest.raises(SettingsError, match="is not valid") as error:
        load(tmp_path)
    for value in ("8.8", "GVH", "bedroom", "192.0", "passwd"):
        assert value not in str(error.value).replace(str(tmp_path), "")


@pytest.mark.parametrize("content", ["", "{", "[]", "5", '{"address": 1}', "[" * 100_000])
def test_a_broken_file_is_an_error(tmp_path, content):
    (tmp_path / "settings.json").write_text(content)
    with pytest.raises(SettingsError, match="is not valid"):
        load(tmp_path)


@pytest.mark.parametrize(
    ("address", "expected"),
    [
        ("192.0.2.7", True),  # for examples, and private as well
        ("8.8.8.8", False),
        ("127.0.0.1", False),
        ("0.0.0.0", False),  # noqa: S104
        ("169.254.1.1", False),
        ("224.0.0.1", False),
        ("255.255.255.255", False),
        ("192.0.2.7:80", False),
        ("fe80::1", False),
        ("gateway", False),
        ("", False),
    ],
)
def test_only_an_ipv4_address_in_the_home_network(address, expected):
    assert is_home_address(address) is expected
