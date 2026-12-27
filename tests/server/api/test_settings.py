import pytest

from home_control_room.mqtt import SettingsError
from home_control_room.server.api.settings import load_settings


def origins(text):
    return load_settings({"HCR_PUBLIC_ORIGINS": text}).origins


def test_only_this_computer_by_default():
    settings = load_settings({})
    assert settings.origins == ("http://localhost:8080",)
    assert settings.web_folder is None
    assert settings.socket is None


def test_an_empty_socket_means_a_port():
    assert load_settings({"HCR_API_SOCKET": ""}).socket is None
    assert load_settings({"HCR_API_SOCKET": "/run/api/api.sock"}).socket == "/run/api/api.sock"


def test_origins_are_written_like_in_a_browser():
    assert origins("https://Home.Example:443 http://127.0.0.1:8080 http://[::1]:80") == (
        "https://home.example",
        "http://127.0.0.1:8080",
        "http://[::1]",
    )


@pytest.mark.parametrize(
    "text",
    ["home.example", "*", "https://", "https://home.example/", "https://home.example/app",
     "https://user@home.example", "https://home.example:x", "ftp://localhost", "https://höme.example",
     "https://home.example?x"],
)  # fmt: skip
def test_wrong_origins(text):
    with pytest.raises(SettingsError, match="HCR_PUBLIC_ORIGINS"):
        origins(text)


@pytest.mark.parametrize("text", ["http://home.example", "http://192.0.2.5:8080"])
def test_other_computers_need_https(text):
    with pytest.raises(SettingsError, match="needs https"):
        origins(text)
