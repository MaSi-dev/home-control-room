import subprocess
import sys

from home_control_room.collectors.govee import bluetooth, cli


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
