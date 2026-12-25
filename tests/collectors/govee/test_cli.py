import asyncio
import contextlib
import functools
import json
import logging
import os
import re
import signal
import subprocess
import sys
from pathlib import Path

import pytest
from support import bluez_replay
from support.fake_broker import wait_until
from support.sensors import BEDROOM, address, write_config

from home_control_room.collectors.govee import bluetooth, cli
from home_control_room.collectors.govee import collector as collector_module
from home_control_room.collectors.govee.collector import Collector, run

ROOM = "attic"  # not a simulated room
SENSOR = "GVH5075_9F9F"
ADDRESS = address(0x9F)


@pytest.fixture(autouse=True)
def restore_log_level():
    package = logging.getLogger("home_control_room")
    level = package.level
    yield
    package.setLevel(level)


@pytest.fixture
def run_with_config(tmp_path, monkeypatch):
    """Run the real command for a moment, with a config file and a fake Bluetooth source."""

    @contextlib.asynccontextmanager
    async def source(receiver):
        assert receiver.identify(BEDROOM.name_ending, ADDRESS) is None  # not configured
        room = receiver.identify(SENSOR, ADDRESS)
        receiver.handle(room, bytes.fromhex("0080D0EC4B00"), -71)
        yield lambda: None

    async def short_run(collector, source):
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(0.2):
                await run(collector, source, tick_interval=0.01)

    def start(*arguments):
        config = write_config(tmp_path / "config.yaml", SENSOR, ROOM, ADDRESS)
        monkeypatch.setattr(bluetooth, "bluetooth_source", source)
        monkeypatch.setattr(cli, "Collector", functools.partial(Collector, report_interval=0.05))
        monkeypatch.setattr(cli, "run", short_run)
        assert cli.main(["--config", str(config), *arguments]) == 0

    return start


def test_configured_sensor_is_printed_with_its_room(run_with_config, capsys):
    run_with_config()
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert len(lines) == 1
    del lines[0]["time"]
    assert lines == [
        {"room": ROOM, "temperature": -5.3, "humidity": 48.4, "battery": 75, "rssi": -71}
    ]


def test_debug_logs_rooms_but_no_sensor_names(run_with_config, caplog):
    run_with_config("--debug")
    assert f"{ROOM}: 1 new advertisements" in caplog.text
    assert "GVH5075" not in caplog.text
    assert "9F9F" not in caplog.text


def test_debug_is_off_by_default_and_never_affects_bleak(run_with_config, caplog):
    run_with_config()
    assert "new advertisements" not in caplog.text
    run_with_config("--debug")
    assert not logging.getLogger("bleak").isEnabledFor(logging.INFO)


def replay_in_own_process(tmp_path, *arguments, code=0, **environment):
    config = write_config(tmp_path / "config.yaml", bluez_replay.NAME, ROOM, bluez_replay.ADDRESS)
    script = Path(bluez_replay.__file__).with_name("replay_cli.py")
    clean = {name: value for name, value in os.environ.items() if name != "BLEAK_LOGGING"}
    result = subprocess.run(  # noqa: S603
        [sys.executable, str(script), str(config), *arguments],
        env=clean | environment,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == code, result.stderr
    lines = [json.loads(line) for line in result.stdout.splitlines()]
    for line in lines:
        del line["time"]
    return lines, result.stderr.splitlines()


@pytest.mark.parametrize("arguments", [[], ["--debug"]])
@pytest.mark.parametrize("environment", [{}, {"BLEAK_LOGGING": "1"}])
def test_real_process_logs_only_our_messages(tmp_path, arguments, environment):
    lines, messages = replay_in_own_process(tmp_path, *arguments, **environment)

    # The output is the same with and without --debug.
    assert lines == [
        {"room": ROOM, "temperature": 20.5, "humidity": 14.9, "battery": 100, "rssi": -60}
    ]
    log = "\n".join(messages)
    assert (f"{ROOM}: 3 new advertisements" in log) == bool(arguments)
    # No names, addresses or detailed messages of any library.
    for private in ("GVH5075", bluez_replay.ADDRESS, bluez_replay.DEVICE):
        assert private not in log
    ours = re.compile(rf"\S+ \S+ (INFO listening for 1 sensors, .*|DEBUG {ROOM}: .*)")
    assert [message for message in messages if not ours.fullmatch(message)] == []


@pytest.mark.parametrize("environment", [{}, {"BLEAK_LOGGING": "1"}])
def test_library_problems_are_logged_without_details(tmp_path, environment):
    _, messages = replay_in_own_process(tmp_path, REPLAY_LIBRARY_PROBLEMS="1", **environment)
    problems = [message for message in messages if "problem reported by" in message]
    assert len(messages) == 3  # the start message and one line for each problem
    assert len(problems) == 2
    assert re.search(r"WARNING .* bleak\.backends\.bluezdbus\.manager, line \d+\. ", problems[0])
    assert re.search(r"ERROR .* line \d+ \(OSError\)\. ", problems[1])
    assert all("restart the collector" in problem for problem in problems)
    log = "\n".join(messages)
    assert "GVH5075" not in log
    assert bluez_replay.ADDRESS not in log


def test_config_error_exits_cleanly_without_sensor_names(tmp_path, caplog):
    config = tmp_path / "config.yaml"
    config.write_text(
        f"govee: {{sensors: {{{SENSOR}: {{room: {ROOM}, address: !!int {ADDRESS}x}}}}}}",
        encoding="utf-8",
    )
    assert cli.main(["--config", str(config)]) == 2
    assert "ValueError" in caplog.text
    assert SENSOR not in caplog.text
    assert ADDRESS not in caplog.text


def test_check_config(tmp_path, monkeypatch, caplog, capsys):
    def forbidden(*arguments):
        raise AssertionError("the check must not start anything")

    monkeypatch.setattr(cli, "run", forbidden)
    monkeypatch.setenv("HCR_MQTT_SOCKET", "/invented.sock")  # incomplete settings do not matter
    config = write_config(tmp_path / "config.yaml", SENSOR, ROOM, ADDRESS)
    assert cli.main(["--check-config", "--config", str(config)]) == 0
    assert "the config file is valid. Number of sensors: 1" in caplog.text

    config.write_text(f"govee: {{sensors: {{{SENSOR}: {ROOM}}}}}", encoding="utf-8")
    assert cli.main(["--check-config", "--config", str(config)]) == 2
    assert "sensor 1 in the list has no Bluetooth address" in caplog.text
    assert SENSOR not in caplog.text
    assert capsys.readouterr().out == ""


def test_private_room_never_gets_out(tmp_path, caplog, capsys):
    for room in (ADDRESS, SENSOR):
        config = write_config(tmp_path / "config.yaml", SENSOR, room, ADDRESS)
        for arguments in (["--check-config"], ["--debug"], []):
            assert cli.main([*arguments, "--config", str(config)]) == 2
    assert caplog.text.count("its room contains an address or the name of a sensor") == 6
    output = caplog.text + "".join(capsys.readouterr())
    assert ADDRESS not in output
    assert SENSOR not in output


@pytest.mark.parametrize("simulation", ["--simulate", "--simulate-attack"])
def test_check_config_does_not_fit_to_a_simulation(capsys, simulation):
    with pytest.raises(SystemExit):
        cli.main(["--check-config", simulation])
    assert "needs no config file" in capsys.readouterr().err


@pytest.mark.parametrize("environment", [{}, {"BLEAK_LOGGING": "1"}])
def test_attack_leaves_no_addresses_or_values_in_any_output(tmp_path, environment):
    """The real process with the real code of bleak, and with an error in the middle."""
    lines, messages = replay_in_own_process(
        tmp_path, "--debug", REPLAY_ATTACK="1", REPLAY_LIBRARY_PROBLEMS="1", **environment
    )
    assert [line["temperature"] for line in lines] == [20.5]
    log = "\n".join(messages)
    assert f"{ROOM}: another device uses the name of this sensor" in log
    assert f"{ROOM}: ignoring readings that jump too far" in log
    for private in (*bluez_replay.PRIVATE, "35.0", "95.0"):
        assert private not in log


@pytest.mark.parametrize(
    ("payload", "problem", "values"),
    [
        ("000A98F16400", "the temperature is out of range", ["69.4", "694", "14.5", "0A98F1"]),
        ("0080D0EC7B00", "the battery level is out of range", ["123", "-5.3", "48.4", "7B"]),
        ("0003215DE400", "the sensor reports an error", ["20.5", "14.9", "228", "E4"]),
        ("0003215D64", "wrong length", ["20.5", "14.9", " 5", "215D"]),
    ],
)
def test_invalid_data_leaves_no_values_in_any_output(tmp_path, payload, problem, values):
    lines, messages = replay_in_own_process(tmp_path, "--debug", REPLAY_DATA=payload)
    assert [line["temperature"] for line in lines] == [20.5]  # from the valid data before
    [message] = [message for message in messages if "invalid" in message]
    text = message.partition("WARNING ")[2]
    assert text == f"{ROOM}: ignoring invalid sensor data: {problem}"
    log = "\n".join(message.split(" ", 2)[2] for message in messages)  # without the time
    for value in values:
        assert value.lower() not in log.lower()


def test_unexpected_error_shows_no_address(tmp_path):
    """Python prints a traceback then. It must not contain the config."""
    _, messages = replay_in_own_process(tmp_path, "--debug", REPLAY_CRASH="1", code=1)
    log = "\n".join(messages)
    assert "RuntimeError: invented crash" in log
    for private in bluez_replay.PRIVATE:
        assert private not in log


def test_missing_config_gives_a_helpful_error(tmp_path, caplog):
    assert cli.main(["--config", str(tmp_path / "missing.yaml")]) == 2
    assert "config.example.yaml" in caplog.text


def test_missing_bluetooth_gives_a_clear_error(tmp_path, monkeypatch, caplog):
    config = write_config(tmp_path / "config.yaml", SENSOR, ROOM, ADDRESS)

    def unavailable(receiver):
        raise bluetooth.BluetoothError("no adapter")

    monkeypatch.setattr(bluetooth, "bluetooth_source", unavailable)
    assert cli.main(["--config", str(config)]) == 1
    assert "Bluetooth is not available: no adapter" in caplog.text
    assert SENSOR not in caplog.text


def test_simulation_needs_no_config(tmp_path, monkeypatch):
    calls = []

    async def fake_run(collector, source):
        calls.append(source)

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "run", fake_run)
    assert cli.main(["--simulate"]) == 0
    assert calls == [cli.simulated_source]


def test_simulated_attack_reaches_the_broker(broker, mqtt_environment, monkeypatch, caplog):
    async def short_run(collector, source):
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(0.5):
                await run(collector, source, tick_interval=0.01)

    monkeypatch.setattr(cli, "run", short_run)
    assert cli.main(["--simulate-attack"]) == 0
    assert "bedroom: another device uses the name of this sensor" in caplog.text
    [(topic, line)] = broker.published
    assert topic == "hcr/readings/govee/rejected"
    message = json.loads(line)
    del message["time"]
    assert message == {"room": "bedroom", "reason": "address"}


def test_rejections_wait_in_the_collector_during_an_outage(
    broker, mqtt_environment, monkeypatch, caplog
):
    """They must not take the place of readings that wait for the broker."""

    @contextlib.asynccontextmanager
    async def silent_source(receiver):
        yield lambda: None

    async def short_run(collector, source):
        async with source(collector):
            for _ in range(5):
                collector.identify("GVH5075_AB12", "invented-address")
                collector.tick()
            broker.start()
            async with asyncio.timeout(5):
                while not broker.published:
                    collector.tick()
                    await asyncio.sleep(0.01)

    broker.stop()
    monkeypatch.setattr(collector_module, "REJECTION_INTERVAL", 0)
    monkeypatch.setattr(cli, "run", short_run)
    monkeypatch.setattr(cli, "simulated_source", silent_source)
    assert cli.main(["--simulate"]) == 0
    assert [topic for topic, _ in broker.published] == ["hcr/readings/govee/rejected"]


def test_ctrl_c_ends_without_a_traceback(monkeypatch):
    def interrupted(options):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "_collect", interrupted)
    assert cli.main(["--simulate"]) == 0


def test_simulation_does_not_load_bluetooth():
    code = "import sys, home_control_room.collectors.govee.cli; sys.exit('bleak' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0  # noqa: S603


def test_interval_works_only_with_the_simulation(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--interval", "5"])
    assert "--interval works only with --simulate" in capsys.readouterr().err


@pytest.fixture
def mqtt_environment(broker, monkeypatch, tmp_path):
    password = tmp_path / "password"
    password.write_text(broker.settings.password, encoding="utf-8")
    monkeypatch.setenv("HCR_MQTT_SOCKET", str(broker.path))
    monkeypatch.setenv("HCR_MQTT_USERNAME", broker.settings.username)
    monkeypatch.setenv("HCR_MQTT_PASSWORD_FILE", str(password))


def test_printed_lines_also_go_to_the_broker(broker, mqtt_environment, run_with_config, capsys):
    run_with_config()
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1
    assert broker.published == [("hcr/readings/govee", lines[0])]


# paho leaves it to Python to close a Unix socket whose connection failed.
@pytest.mark.filterwarnings("ignore:unclosed <socket:ResourceWarning")
def test_missing_broker_does_not_disturb_the_collector(
    broker, mqtt_environment, run_with_config, capsys, caplog
):
    broker.stop()
    run_with_config()
    assert len(capsys.readouterr().out.splitlines()) == 1
    assert "no connection to the MQTT broker (No such file or directory)" in caplog.text


def test_simulation_with_an_interval_goes_to_the_broker(broker, mqtt_environment):
    """The real program in its own process, stopped as by systemd."""
    # Programs that a shell runs in the background ignore Ctrl+C, and we would inherit that.
    code = (
        "import signal, sys; signal.signal(signal.SIGINT, signal.default_int_handler); "
        "from home_control_room.collectors.govee.cli import main; "
        "sys.exit(main(['--simulate', '--interval', '2']))"
    )
    with subprocess.Popen(  # noqa: S603
        [sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    ) as process:
        try:
            wait_until(lambda: len(broker.published) >= 3, seconds=15)
            process.send_signal(signal.SIGINT)
            output, messages = process.communicate(timeout=10)
        finally:
            process.kill()
    assert process.returncode == 0, messages
    assert [line for _, line in broker.published] == output.splitlines()
    rooms = {json.loads(line)["room"] for line in output.splitlines()}
    assert rooms == {"bedroom", "living_room", "bathroom"}


def test_wrong_mqtt_settings_stop_with_an_error(monkeypatch, caplog):
    monkeypatch.setenv("HCR_MQTT_SOCKET", "/run/mqtt.sock")
    assert cli.main(["--simulate"]) == 2
    assert "MQTT settings: HCR_MQTT_USERNAME is missing" in caplog.text
