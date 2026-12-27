"""The proof that this package cannot change a device.

The key of the pairing would allow it, so only our own code prevents it. Three things are shown:
the words for changes are nowhere in the code, only the two lists of allowed requests exist, and a
complete run sends nothing else.
"""

import ast
import re
from pathlib import Path

import pytest
from support.bosch import HOME, ROOMS, connect, register
from support.fake_broker import wait_until

from home_control_room.collectors import bosch
from home_control_room.collectors.bosch import client as client_module
from home_control_room.collectors.bosch import pairing
from home_control_room.collectors.bosch.client import Client
from home_control_room.collectors.bosch.collector import Follower
from home_control_room.collectors.bosch.connection import Connection, RequestRefused

FOLDER = Path(bosch.__file__).parent
MODULES = sorted(FOLDER.rglob("*.py"))
# The simulator plays the other side, so it may say POST too.
READS = {
    ("GET", "/smarthome/rooms"),
    ("GET", "/smarthome/devices"),
    ("GET", "/smarthome/services"),
}
LONG_POLLING = ("POST", "/remote/json-rpc")
PAIRING = ("POST", "/smarthome/clients")


def strings(module):
    """Return all texts in the code, without comments and docstrings."""
    tree = ast.parse(module.read_text())
    comments = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)}
    return [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in comments
    ]


def test_there_are_modules_to_look_at():
    assert {"client.py", "collector.py", "connection.py", "pairing.py"} <= {m.name for m in MODULES}


@pytest.mark.parametrize("module", MODULES, ids=lambda module: module.name)
def test_no_module_contains_a_method_that_changes_something(module):
    assert not re.search(r"\b(PUT|PATCH|DELETE)\b", module.read_text())
    assert not {"put", "patch", "delete"} & {text.strip().casefold() for text in strings(module)}


def test_only_two_modules_and_the_simulator_can_post():
    found = {module.name for module in MODULES if "POST" in strings(module)}
    assert found == {"client.py", "pairing.py", "simulator.py"}


def test_only_the_connection_knows_how_to_send():
    """No other module can go around the list of allowed requests."""
    tools = {"http", "socket", "ssl", "urllib"}
    for module in MODULES:
        if module.name in ("connection.py", "simulator.py"):
            continue
        tree = ast.parse(module.read_text())
        imported = {
            name.name.partition(".")[0]
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            for name in node.names
        } | {
            (node.module or "").partition(".")[0]
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
        }
        assert not imported & tools, module.name


def test_only_one_place_sends():
    code = (FOLDER / "connection.py").read_text()
    assert code.count("self._http.request(") == 1
    assert not re.search(r"\.(send|sendall|putrequest|endheaders|write)\(", code)


def test_the_lists_are_exactly_these():
    assert READS | {LONG_POLLING} == client_module.ALLOWED
    assert {"RE/subscribe", "RE/longPoll", "RE/unsubscribe"} == client_module.ALLOWED_CALLS
    assert {PAIRING} == pairing.ALLOWED


def test_another_call_is_refused(controller, tmp_path, certificates):
    client = connect(controller, tmp_path, certificates.root)
    controller.requests.clear()
    with pytest.raises(ValueError, match="not in the list"):
        client._call("RE/somethingElse", [], 1)
    with pytest.raises(ValueError, match="not in the list"):
        client.read("/smarthome/scenarios")
    assert controller.requests == []


def test_a_complete_run_sends_nothing_else(controller, tmp_path, certificates):
    """From the pairing to the clean end, with a change, a lost subscription and errors."""
    client = connect(controller, tmp_path, certificates.root)
    assert isinstance(client, Client)
    follower = Follower(client, ROOMS, pause=0.01, retry_delay=0.05)
    follower.start()
    wait_until(lambda: follower.latest)
    controller.rooms[0].temperature = 15.5
    controller.send(*controller.rooms[0].services())
    wait_until(lambda: follower.latest.rooms["bedroom"].temperature == 15.5)
    count = len([request for request in controller.requests if request.call == "RE/subscribe"])
    controller.forget_subscriptions()
    wait_until(lambda: controller.subscriptions == 1)
    controller.faults["/remote/json-rpc"] = [(500, {})]
    wait_until(lambda: not controller.faults["/remote/json-rpc"])
    wait_until(lambda: controller.subscriptions == 1)
    follower.stop()
    assert not follower.is_running

    first, *sent = controller.requests
    assert (first.method, first.path) == PAIRING
    assert {(request.method, request.path) for request in sent} == READS - {
        ("GET", "/smarthome/rooms")
    } | {LONG_POLLING}
    calls = [request.call for request in sent if request.method == "POST"]
    assert set(calls) == {"RE/subscribe", "RE/longPoll", "RE/unsubscribe"}
    assert calls.count("RE/subscribe") > count
    assert calls[-1] == "RE/unsubscribe"
    assert controller.subscriptions == 0


def test_the_simulator_notices_every_request(controller, tmp_path, certificates):
    """Otherwise the test above would prove nothing."""
    settings, files = register(controller, tmp_path, certificates.root)
    path = "/smarthome/devices/x/services/RoomClimateControl/state"
    for method in ("PUT", "DELETE", "PATCH", "POST"):
        connection = Connection(
            HOME,
            controller.port,
            files,
            controller_id=settings.controller_id,
            allowed={(method, path)},
            root=certificates.root,
        )
        with pytest.raises(RequestRefused):
            connection.request(method, path, {}, timeout=5)
        assert (controller.requests[-1].method, controller.requests[-1].path) == (method, path)
