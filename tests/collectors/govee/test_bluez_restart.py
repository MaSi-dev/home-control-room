"""Test the recovery with a real D-Bus server and a fake BlueZ service, without Bluetooth.

The command must end with an error in each case, so that systemd starts it again.
"""

import contextlib
import json
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path

import pytest
from support.sensors import BEDROOM, write_config

from home_control_room.collectors.govee import bluetooth, bluez_monitor
from home_control_room.collectors.govee.collector import SILENCE_LIMIT

SUPPORT = Path(__file__).parents[2] / "support"
NAME = "GVH5075_AB12"
DBUS_DAEMON = os.environ.get("DBUS_DAEMON") or shutil.which("dbus-daemon")

pytestmark = pytest.mark.skipif(
    # In CI, a missing server must be an error and not a silent gap.
    DBUS_DAEMON is None and "CI" not in os.environ,
    reason="needs dbus-daemon",
)

BUS_CONFIG = """<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig>
  <listen>unix:path={directory}/bus</listen>
  <servicedir>{directory}</servicedir>
  <policy context="default">
    <allow user="*"/>
    <allow own="*"/>
    <allow send_type="method_call"/>
    <allow send_type="signal"/>
    <allow send_requested_reply="true" send_type="method_return"/>
    <allow send_requested_reply="true" send_type="error"/>
    <allow receive_type="method_call"/>
    <allow receive_type="signal"/>
    <allow receive_type="method_return"/>
    <allow receive_type="error"/>
  </policy>
</busconfig>
"""


class System:
    """A D-Bus server with programs that run on it."""

    def __init__(self, directory, environment):
        self.directory = directory
        self.environment = environment
        self.running = []

    def start(self, script, *arguments):
        process = subprocess.Popen(  # noqa: S603
            [sys.executable, str(SUPPORT / script), *arguments],
            env=self.environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.running.append(process)
        return process

    def start_bluez(self, *options):
        process = self.start("fake_bluez.py", NAME, *options)
        assert process.stdout.readline() == "ready\n"
        return process

    def start_collector(self):
        config = write_config(self.directory / "config.yaml")
        return self.start("bus_cli.py", str(config))


@pytest.fixture
def system(tmp_path_factory):
    # The path of a socket must be short, which pytest's own folders are not.
    with contextlib.ExitStack() as cleanup:
        directory = tmp_path_factory.mktemp("bus")
        link = Path("/tmp") / f"hcr-{os.getpid()}"  # noqa: S108
        link.symlink_to(directory)
        cleanup.callback(link.unlink)
        config = directory / "bus.conf"
        config.write_text(BUS_CONFIG.format(directory=link), encoding="utf-8")
        # As on Debian: a call to BlueZ starts it if it is not running. Here it leaves a mark.
        (directory / "org.bluez.service").write_text(
            f"[D-BUS Service]\nName=org.bluez\nExec={shutil.which('touch')} {link}/was-started\n",
            encoding="utf-8",
        )
        server = subprocess.Popen(  # noqa: S603
            [DBUS_DAEMON, f"--config-file={config}", "--nofork", "--print-address"],
            stdout=subprocess.PIPE,
            text=True,
        )
        cleanup.callback(server.wait)
        cleanup.callback(server.kill)
        address = server.stdout.readline().strip()
        state = System(directory, os.environ | {"DBUS_SYSTEM_BUS_ADDRESS": address})
        state.server = server
        yield state
        for process in state.running:
            process.kill()
            process.communicate()
        server.stdout.close()


def finish(collector):
    output, log = collector.communicate(timeout=8)
    assert NAME not in log
    assert BEDROOM.address not in output + log
    assert "Traceback" not in log
    return collector.returncode, output, log


def test_readings_arrive_and_ctrl_c_stops_the_scan(system):
    bluez = system.start_bluez()
    collector = system.start_collector()
    line = json.loads(collector.stdout.readline())
    assert (line["room"], line["temperature"]) == ("attic", 20.5)

    collector.send_signal(signal.SIGINT)
    code, _, log = finish(collector)
    assert code == 0
    assert "WARNING" not in log
    bluez.kill()
    # No connecting or pairing. bleak clears its filter at the end.
    assert bluez.stdout.read().split() == [
        "SetDiscoveryFilter",
        "StartDiscovery",
        "StopDiscovery",
        "SetDiscoveryFilter",
    ]


def test_imitated_sensor_is_ignored(system):
    bluez = system.start_bluez()
    collector = system.start_collector()
    collector.stdout.readline()
    bluez.send_signal(signal.SIGUSR2)
    lines = [json.loads(collector.stdout.readline()) for _ in range(3)]
    assert {line["temperature"] for line in lines} == {20.5}
    collector.send_signal(signal.SIGINT)
    code, _, log = finish(collector)
    assert code == 0
    assert log.count("attic: another device uses the name of this sensor") == 1
    assert "02:00" not in log


def test_restart_of_bluetooth_ends_the_collector_and_the_next_start_works(system):
    first = system.start_bluez()
    collector = system.start_collector()
    collector.stdout.readline()
    first.kill()
    first.wait()
    system.start_bluez()
    code, _, log = finish(collector)
    assert code == 1
    # Depends on whether a check happens during the short gap.
    assert "the Bluetooth service was restarted" in log or "service has stopped" in log

    again = system.start_collector()
    assert json.loads(again.stdout.readline())["room"] == "attic"


def test_stopped_bluetooth_service(system):
    bluez = system.start_bluez()
    collector = system.start_collector()
    collector.stdout.readline()
    bluez.kill()
    code, _, log = finish(collector)
    assert code == 1
    assert "the Bluetooth service has stopped" in log
    assert not (system.directory / "was-started").exists()


def test_ended_scan(system):
    bluez = system.start_bluez()
    collector = system.start_collector()
    collector.stdout.readline()
    bluez.send_signal(signal.SIGUSR1)
    code, _, log = finish(collector)
    assert code == 1
    assert "the Bluetooth scan has stopped" in log


def test_service_that_does_not_answer(system):
    bluez = system.start_bluez()
    collector = system.start_collector()
    collector.stdout.readline()
    bluez.send_signal(signal.SIGSTOP)
    code, _, log = finish(collector)
    assert code == 1
    assert "the Bluetooth service does not answer" in log


def test_scan_that_finds_nothing_at_all(system):
    system.start_bluez("--silent")
    code, output, log = finish(system.start_collector())
    assert (code, output) == (1, "")
    assert "no data from any Bluetooth device" in log


def test_scan_that_never_starts(system):
    system.start_bluez("--stuck")
    code, output, log = finish(system.start_collector())
    assert (code, output) == (1, "")
    assert "TimeoutError" in log


def test_ctrl_c_does_not_start_a_stopped_bluetooth_service(system):
    # The collector has not noticed yet that the service is gone, and tries to end its scan.
    bluez = system.start_bluez()
    collector = system.start_collector()
    collector.stdout.readline()
    bluez.kill()
    bluez.wait()
    collector.send_signal(signal.SIGINT)
    code, _, _ = finish(collector)
    assert code in (0, 1)
    assert not (system.directory / "was-started").exists()


def test_end_of_the_d_bus_server(system):
    system.start_bluez()
    collector = system.start_collector()
    collector.stdout.readline()
    system.server.kill()
    code, _, log = finish(collector)
    assert code == 1
    assert "the connection to the Bluetooth service was lost" in log


def test_start_without_bluetooth_service(system):
    code, _, log = finish(system.start_collector())
    assert code == 1
    assert "systemctl status bluetooth" in log
    assert not (system.directory / "was-started").exists()


def test_regular_data_keeps_the_collector_running(system):
    system.start_bluez()
    collector = system.start_collector()
    with pytest.raises(subprocess.TimeoutExpired):
        collector.wait(timeout=2)  # twice the limit without data


def test_real_limits_fit_together():
    # The tests above use shorter times.
    assert bluez_monitor.SIGNAL_LIMIT == 900 > SILENCE_LIMIT
    assert bluez_monitor.CHECK_INTERVAL == bluez_monitor.ANSWER_TIMEOUT == 10
    # The service file gives the start 60 seconds.
    assert bluetooth.START_TIMEOUT == 30
