import pytest

from home_control_room.mqtt import BrokerSettings, SettingsError, load_broker_settings


@pytest.fixture
def password_file(tmp_path):
    path = tmp_path / "password"
    path.write_text("secret\n", encoding="utf-8")
    return path


def environment(password_file, **changes):
    values = {"HOST": "broker", "USERNAME": "somebody", "PASSWORD_FILE": str(password_file)}
    return {f"HCR_MQTT_{name}": value for name, value in (values | changes).items()}


def test_mqtt_is_off_without_an_address():
    assert load_broker_settings({}) is None
    assert load_broker_settings({"HCR_MQTT_SOCKET": "", "HCR_MQTT_USERNAME": "somebody"}) is None


def test_address_is_a_host_or_a_socket(password_file):
    assert load_broker_settings(environment(password_file)) == BrokerSettings(
        "broker", False, "somebody", "secret"
    )
    assert load_broker_settings(
        environment(password_file, HOST="", SOCKET="/run/mqtt.sock")
    ) == BrokerSettings("/run/mqtt.sock", True, "somebody", "secret")


def test_password_is_not_shown(password_file):
    assert "secret" not in repr(load_broker_settings(environment(password_file)))


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"SOCKET": "/run/mqtt.sock"}, "only one of"),
        ({"USERNAME": ""}, "HCR_MQTT_USERNAME is missing"),
        ({"PASSWORD_FILE": ""}, "HCR_MQTT_PASSWORD_FILE is missing"),
        ({"PASSWORD_FILE": "/does/not/exist"}, "cannot read /does/not/exist .*No such file"),
    ],
)
def test_incomplete_settings_are_an_error(password_file, changes, message):
    with pytest.raises(SettingsError, match=message):
        load_broker_settings(environment(password_file, **changes))


@pytest.mark.parametrize(("content", "message"), [(b" \n", "is empty"), (b"\xff", "not a text")])
def test_unusable_password_file_is_an_error(password_file, content, message):
    password_file.write_bytes(content)
    with pytest.raises(SettingsError, match=message):
        load_broker_settings(environment(password_file))
