"""The real commands, as they run in the containers."""

import ast
import json
import logging
import os
import re
import signal
import subprocess
import sys
from pathlib import Path

import pytest
from support import tradfri_cli
from support.fake_broker import wait_until
from support.terminal import run_in_terminal

from home_control_room.collectors import tradfri
from home_control_room.collectors.tradfri import cli, dialog, settings
from home_control_room.collectors.tradfri.settings import ChosenLight, Settings
from home_control_room.collectors.tradfri.simulator import CHOSEN_LIGHTS, SECURITY_CODE

COMMAND = [sys.executable, "-m", "home_control_room.collectors.tradfri"]
IDENTITY = "hcr-0123456789abcdef"
SETTINGS = Settings("192.0.2.7", IDENTITY, {1: ChosenLight("bedroom", "Ceiling")})


@pytest.fixture(autouse=True)
def log_level(library):
    """The command changes the log level of our whole program, also for the tests after this one."""
    logger = logging.getLogger("home_control_room")
    before = logger.level
    yield
    logger.setLevel(before)


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """A folder with a complete pairing."""
    folder = tmp_path / "ikea"
    folder.mkdir()
    settings.save_key(folder, IDENTITY, "InventedKey12345")
    settings.save(folder, SETTINGS)
    monkeypatch.setattr(cli, "FOLDER", folder)
    return folder


@pytest.fixture
def login(tmp_path, monkeypatch):
    password = tmp_path / "password"
    password.write_text("right password")
    monkeypatch.setenv("HCR_MQTT_HOST", "broker.invalid")
    monkeypatch.setenv("HCR_MQTT_USERNAME", "ikea")
    monkeypatch.setenv("HCR_MQTT_PASSWORD_FILE", str(password))
    return password


def test_check_accepts_a_complete_pairing(folder, login):
    assert cli.main(["--check"]) == 0


def test_check_finds_what_is_missing(folder, login, caplog):
    login.unlink()
    assert cli.main(["--check"]) == 2
    assert "HCR_MQTT_PASSWORD_FILE" in caplog.text
    login.write_text("right password")
    next(folder.glob("*.key")).unlink()
    assert cli.main(["--check"]) == 2
    assert "cannot read the key" in caplog.text
    (folder / "settings.json").unlink()
    assert cli.main(["--check"]) == 2
    assert "there is no pairing" in caplog.text


def test_check_needs_a_light(folder, login, caplog):
    settings.save(folder, Settings("192.0.2.7", IDENTITY, {}))
    assert cli.main(["--check"]) == 2
    assert "no light was chosen" in caplog.text


def test_check_needs_a_broker(folder, caplog):
    assert cli.main(["--check"]) == 2
    assert "HCR_MQTT_HOST is missing" in caplog.text


def test_pair_gets_the_rooms_of_the_server(folder, monkeypatch):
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


def test_there_is_no_option_for_a_code_or_without_encryption():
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
        wait_until(lambda: len(broker.published) == 4 or process.poll() is not None, 20)
        process.send_signal(number)
        _, log = process.communicate(timeout=10)
    finally:
        process.kill()
    assert process.returncode == 0, log
    documents = [json.loads(line) for _, line in broker.published]
    assert {(document["room"], document["light"]) for document in documents} == {
        (light.room, light.name) for light in CHOSEN_LIGHTS.values()
    }
    assert "Traceback" not in log
    assert "following 4 lights" in log


def test_the_code_and_the_key_are_nowhere_but_in_the_key_file(gateway, tmp_path):
    """The real command in a real terminal, first with a wrong code."""
    folder = tmp_path / "ikea"
    folder.mkdir()
    wrong = "Wrong1234Example"
    answers = ["127.0.0.1", wrong, SECURITY_CODE, "attic", "", "-", "-", "-"]
    command = [sys.executable, tradfri_cli.__file__, str(folder), str(gateway.port)]
    code, shown = run_in_terminal(command, answers, cwd=tmp_path)
    assert code == 0, shown
    assert "did not accept this code" in shown
    ((identity, key),) = gateway.keys.items()
    # The terminal shows what somebody types, except the code.
    assert "attic" in shown
    for secret in (SECURITY_CODE, wrong, key, identity):
        assert secret not in shown
    found = {file: file.read_text() for file in tmp_path.rglob("*") if file.is_file()}
    assert {file.name for file in found} == {f"{identity}.key", "settings.json"}
    assert [file.name for file, text in found.items() if key in text] == [f"{identity}.key"]
    assert not [file for file, text in found.items() if SECURITY_CODE in text]


def test_no_other_program_and_no_variable_gets_a_secret():
    """So nothing can be on a command line or in the environment of a program."""
    for module in Path(tradfri.__file__).parent.glob("*.py"):
        code = module.read_text()
        tree = ast.parse(code)
        imported = {
            alias.name.partition(".")[0]
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            for alias in node.names
        }
        assert not imported & {"subprocess", "multiprocessing", "pty"}, module.name
        assert not re.search(r"os\.(system|popen|exec|spawn|putenv)|environ\[", code), module.name
