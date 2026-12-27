import json
import stat
from dataclasses import asdict, replace

import pytest

from home_control_room.collectors.bosch.settings import (
    Settings,
    is_home_address,
    load,
    save,
)
from home_control_room.mqtt import SettingsError

CLIENT = "oss_home_control_room_test"
SETTINGS = Settings("192.0.2.7", "00-00-5e-00-53-10", CLIENT, {"hz_1": "bedroom"})


def write(folder, **changes):
    (folder / "settings.json").write_text(json.dumps(asdict(SETTINGS) | changes))


def test_what_was_saved_is_loaded_again(tmp_path):
    save(tmp_path, SETTINGS)
    assert load(tmp_path) == SETTINGS
    newer = replace(SETTINGS, rooms={"hz_2": "küche"})
    save(tmp_path, newer)
    assert load(tmp_path) == newer
    assert [file.name for file in tmp_path.iterdir()] == ["settings.json"]


def test_only_the_owner_can_read_the_settings(tmp_path):
    save(tmp_path, SETTINGS)
    assert stat.S_IMODE((tmp_path / "settings.json").stat().st_mode) == 0o400


def test_the_keys_of_older_pairings_are_deleted(tmp_path):
    names = [f"{CLIENT}.key", f"{CLIENT}.crt", "oss_old.key", "oss_old.crt"]
    for name in names:
        (tmp_path / name).touch()
    save(tmp_path, SETTINGS)
    assert {file.name for file in tmp_path.iterdir()} == {"settings.json", *names[:2]}


def test_a_rest_of_an_interrupted_save_does_no_harm(tmp_path):
    (tmp_path / "settings.json.new").write_text("half")
    save(tmp_path, SETTINGS)
    assert load(tmp_path) == SETTINGS


def test_the_settings_do_not_show_private_values(tmp_path):
    for private in ("192.0.2.7", "00-00", "hz_1"):
        assert private not in repr(SETTINGS)


def test_without_a_pairing(tmp_path):
    with pytest.raises(SettingsError, match="there is no pairing"):
        load(tmp_path)


def test_a_folder_without_rights(tmp_path):
    (tmp_path / "settings.json").mkdir()
    with pytest.raises(SettingsError, match="cannot read"):
        load(tmp_path)


@pytest.mark.parametrize(
    "changes",
    [
        {"address": "8.8.8.8"},
        {"address": 5},
        {"controller_id": None},
        {"client": None},
        {"extra": 1},
        {"rooms": ["bedroom"]},
        {"rooms": {"hz_1": 5}},
        {"rooms": {"hz_1": ""}},
        {"rooms": {"hz_1": "GVH5075_AB12"}},
        {"rooms": {"hz_1": "00-00-5E-00-53-01"}},
        {"rooms": {"hz_1": "bedroom", "hz_2": "bedroom"}},
    ],
)
def test_wrong_settings_are_an_error_that_quotes_nothing(tmp_path, changes):
    write(tmp_path, **changes)
    with pytest.raises(SettingsError, match="is not valid") as error:
        load(tmp_path)
    for value in ("8.8", "GVH", "hz_1", "192.0"):
        assert value not in str(error.value).replace(str(tmp_path), "")


@pytest.mark.parametrize("content", ["", "{", "[]", "5", '{"address": 1}'])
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
        ("192.0.2", False),
        ("192.0.2.7:80", False),
        ("fe80::1", False),
        ("controller", False),
        ("", False),
    ],
)
def test_only_an_ipv4_address_in_the_home_network(address, expected):
    assert is_home_address(address) is expected
