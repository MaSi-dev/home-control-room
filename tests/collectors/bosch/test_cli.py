"""The real commands, as they run in the containers."""

import json
import logging
import os
import re
import signal
import subprocess
import sys

import pytest
from support.bosch import ROOMS
from support.fake_broker import wait_until

from home_control_room.collectors.bosch import cli, dialog, pairing, settings
from home_control_room.collectors.bosch.settings import Settings

COMMAND = [sys.executable, "-m", "home_control_room.collectors.bosch"]


@pytest.fixture(autouse=True)
def log_level():
    """The command changes the log level of our whole program, also for the tests after this one."""
    logger = logging.getLogger("home_control_room")
    before = logger.level
    yield
    logger.setLevel(before)


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """A folder with a complete pairing."""
    folder = tmp_path / "bosch"
    folder.mkdir()
    client = pairing.create_client(folder)
    settings.save(folder, Settings("192.0.2.7", "00-00-5e-00-53-10", client, {"hz_1": "bedroom"}))
    monkeypatch.setattr(cli, "FOLDER", folder)
    return folder


@pytest.fixture
def login(tmp_path, monkeypatch):
    password = tmp_path / "password"
    password.write_text("right password")
    monkeypatch.setenv("HCR_MQTT_HOST", "broker.invalid")
    monkeypatch.setenv("HCR_MQTT_USERNAME", "bosch")
    monkeypatch.setenv("HCR_MQTT_PASSWORD_FILE", str(password))
    return password


def test_check_accepts_a_complete_pairing(folder, login):
    assert cli.main(["--check"]) == 0


def test_check_finds_what_is_missing(folder, login, caplog):
    login.unlink()
    assert cli.main(["--check"]) == 2
    assert "HCR_MQTT_PASSWORD_FILE" in caplog.text
    login.write_text("right password")
    key = next(folder.glob("*.key"))
    key.unlink()
    assert cli.main(["--check"]) == 2
    assert "our key and certificate" in caplog.text
    (folder / "settings.json").unlink()
    assert cli.main(["--check"]) == 2
    assert "there is no pairing" in caplog.text


def test_check_needs_a_room(folder, login, caplog):
    settings.save(folder, Settings("192.0.2.7", "x", next(folder.glob("*.key")).stem, {}))
    assert cli.main(["--check"]) == 2
    assert "no room was chosen" in caplog.text


def test_check_needs_a_broker(folder, caplog):
    assert cli.main(["--check"]) == 2
    assert "HCR_MQTT_HOST is missing" in caplog.text


def test_pair_gets_the_rooms_of_the_server(folder, monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(dialog, "pair", lambda *arguments: calls.append(arguments))
    monkeypatch.setenv("HCR_ROOMS", '["bedroom", "küche"]')
    assert cli.main(["--pair"]) == 0
    monkeypatch.setenv("HCR_ROOMS", "")
    assert cli.main(["--pair"]) == 0
    assert calls == [(folder, ["bedroom", "küche"]), (folder, [])]


def test_a_cancelled_pairing_is_an_error(folder, monkeypatch, capsys):
    def cancel(*arguments):
        raise dialog.Cancelled("cancelled")

    monkeypatch.setattr(dialog, "pair", cancel)
    assert cli.main(["--pair"]) == 1
    assert "cancelled." in capsys.readouterr().err


def test_there_is_no_option_for_another_authority_or_without_checks():
    result = subprocess.run([*COMMAND, "--help"], capture_output=True, text=True, check=True)  # noqa: S603
    options = set(re.findall(r"--\w[\w-]*", result.stdout))
    assert options == {"--help", "--pair", "--check", "--simulate"}


@pytest.mark.parametrize("number", [signal.SIGINT, signal.SIGTERM])
def test_the_simulation_sends_messages_and_ends_cleanly(broker, tmp_path, number):
    password = tmp_path / "password"
    password.write_text("right password")
    process = subprocess.Popen(  # noqa: S603
        [*COMMAND, "--simulate"],
        env={
            **os.environ,
            "HCR_MQTT_SOCKET": str(broker.path),
            "HCR_MQTT_USERNAME": broker.settings.username,
            "HCR_MQTT_PASSWORD_FILE": str(password),
        },
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        wait_until(lambda: len(broker.published) == 3 or process.poll() is not None, 20)
        process.send_signal(number)
        _, log = process.communicate(timeout=10)
    finally:
        process.kill()
    assert process.returncode == 0, log
    documents = [json.loads(line) for _, line in broker.published]
    assert {document["room"] for document in documents} == set(ROOMS.values())
    assert all(5 < document["temperature"] < 35 for document in documents)
    assert "Traceback" not in log
    assert "following 3 rooms" in log
