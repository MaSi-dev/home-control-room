import asyncio
import contextlib
import json
import logging
import subprocess
import sys

import pytest

from home_control_room.collectors.govee import bluetooth, cli
from home_control_room.collectors.govee.collector import Collector, run

ROOM = "attic"  # not a simulated room
SENSOR = "GVH5075_9F9F"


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
    async def source(handler):
        handler(SENSOR, bytes.fromhex("0080D0EC4B00"), -71)
        handler("GVH5075_AB12", bytes.fromhex("0003215D6400"), -60)  # not configured
        yield

    async def short_run(collector, source):
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(0.2):
                await run(collector, source, tick_interval=0.01)

    def start(*arguments):
        config = tmp_path / "config.yaml"
        config.write_text(f"govee: {{sensors: {{{SENSOR}: {ROOM}}}}}", encoding="utf-8")
        monkeypatch.setattr(bluetooth, "bluetooth_source", source)
        monkeypatch.setattr(cli, "Collector", lambda s: Collector(s, report_interval=0.05))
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


def test_missing_config_gives_a_helpful_error(tmp_path, caplog):
    assert cli.main(["--config", str(tmp_path / "missing.yaml")]) == 2
    assert "config.example.yaml" in caplog.text


def test_missing_bluetooth_gives_a_clear_error(tmp_path, monkeypatch, caplog):
    config = tmp_path / "config.yaml"
    config.write_text("govee: {sensors: {AB12: bedroom}}", encoding="utf-8")

    def unavailable(handler):
        raise bluetooth.BluetoothError("no adapter")

    monkeypatch.setattr(bluetooth, "bluetooth_source", unavailable)
    assert cli.main(["--config", str(config)]) == 1
    assert "Bluetooth is not available: no adapter" in caplog.text


def test_simulation_needs_no_config(tmp_path, monkeypatch):
    calls = []

    async def fake_run(collector, source):
        calls.append(source)

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "run", fake_run)
    assert cli.main(["--simulate"]) == 0
    assert calls == [cli.simulated_source]


def test_ctrl_c_ends_without_a_traceback(monkeypatch):
    def interrupted(config, simulate):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "_collect", interrupted)
    assert cli.main(["--simulate"]) == 0


def test_simulation_does_not_load_bluetooth():
    code = "import sys, home_control_room.collectors.govee.cli; sys.exit('bleak' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0  # noqa: S603
