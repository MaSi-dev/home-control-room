"""The proof that this package cannot change a light.

The key of the pairing would allow it, so only our own code prevents it. Three things are shown:
the code contains no other request than GET and the one POST of the pairing, everything passes one
place that checks this, and a complete run sends nothing else.
"""

import ast
import asyncio
import inspect
import re
from pathlib import Path

import pytest
from support.tradfri import SHORT_ANSWER, connect, register

from home_control_room.collectors import tradfri
from home_control_room.collectors.tradfri import coap, pairing, simulator
from home_control_room.collectors.tradfri.client import Client
from home_control_room.collectors.tradfri.coap import Kind
from home_control_room.collectors.tradfri.collector import Collector
from home_control_room.collectors.tradfri.dtls import Connection
from home_control_room.collectors.tradfri.session import Session
from home_control_room.collectors.tradfri.simulator import CHOSEN_LIGHTS, Request

FOLDER = Path(tradfri.__file__).parent
MODULES = sorted(FOLDER.rglob("*.py"))
# The simulator plays the other side.
OURS = [module for module in MODULES if module.name != "simulator.py"]
GET, POST, PUT, DELETE, FETCH, PATCH, IPATCH = range(1, 8)
PAIRING = Request(POST, ("15011", "9063"))


def calls(module):
    """Return the names of all functions and methods that a module calls."""
    return [
        node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        for node in ast.walk(ast.parse(module.read_text()))
        if isinstance(node, ast.Call)
    ]


def users_of(name):
    return {module.name for module in OURS if name in calls(module)}


def test_there_are_modules_to_look_at():
    assert {"client.py", "coap.py", "dtls.py", "pairing.py", "session.py"} <= {
        module.name for module in OURS
    }


@pytest.mark.parametrize("module", MODULES, ids=lambda module: module.name)
def test_no_module_knows_a_method_that_changes_something(module):
    assert not re.search(r"\b(PUT|PATCH|IPATCH|DELETE)\b", module.read_text())


def test_only_the_pairing_can_post():
    names = {
        module.name
        for module in OURS
        for node in ast.walk(ast.parse(module.read_text()))
        if isinstance(node, ast.Name) and node.id == "POST"
    }
    assert names == {"pairing.py"}
    assert (PAIRING.code, PAIRING.path) == (pairing.POST, pairing.NEW_KEY)


def test_everything_that_is_sent_goes_through_one_place():
    assert users_of("SSL_write") == set()  # never called directly, only given to `_call`
    assert [m.name for m in OURS if "SSL_write" in m.read_text()] == ["dtls.py", "openssl.py"]
    assert (FOLDER / "dtls.py").read_text().count("SSL_write") == 1
    assert users_of("send") == {"session.py"}
    assert users_of("sendto") | users_of("sendall") | users_of("sendmsg") == set()
    assert users_of("Session") == {"client.py", "pairing.py"}
    assert users_of("ask") == {"client.py", "pairing.py"}
    assert users_of("Connection") == {"client.py", "pairing.py"}


def test_a_message_with_a_free_code_exists_only_for_the_pairing():
    assert users_of("encode_header") == {"coap.py", "pairing.py"}
    creators = [
        name
        for name, function in inspect.getmembers(coap, inspect.isfunction)
        if "code" in inspect.signature(function).parameters
    ]
    assert creators == ["code_text", "encode_header"]


@pytest.mark.parametrize("code", [0, *range(POST, IPATCH + 1), 0x45, 0xFF])
def test_the_session_of_the_client_refuses_other_codes(gateway, code):
    client = connect(gateway)

    async def scenario():
        await client.device_ids()
        with pytest.raises(ValueError, match="not the allowed one"):
            await client._session.ask(
                lambda number, token: coap.encode_header(Kind.CONFIRM, code, number, token)
            )
        client.close()

    asyncio.run(scenario())
    assert gateway.requests == [Request(GET, ("15001",))]


def test_a_complete_run_sends_nothing_else(gateway):
    """From the pairing to the clean end, with a change, lost connections and errors."""
    identity, key = register(gateway)
    client = Client(gateway.address, identity, key, port=gateway.port, times=SHORT_ANSWER)
    messages = []

    async def scenario():
        collector = Collector(
            client, CHOSEN_LIGHTS, messages.append, interval=0.01, pause=0.01, retry_delay=0.01
        )
        following = asyncio.create_task(collector.follow())

        async def next_round():
            count = len(messages)
            async with asyncio.timeout(10):
                while len(messages) < count + 8:  # noqa: ASYNC110
                    await asyncio.sleep(0.005)

        await next_round()
        gateway.devices[65537]["3311"][0]["5850"] = 0
        gateway.answers_later = True
        gateway.block_size = 64
        await next_round()
        gateway.forget_connections()
        await next_round()
        gateway.faults[("15001",)] = [(0xA0, b""), (0x45, b"junk")]
        await next_round()
        following.cancel()
        await asyncio.gather(following, return_exceptions=True)

    asyncio.run(scenario())
    first, *sent = gateway.requests
    assert first == PAIRING
    assert set(sent) == {Request(GET, ("15001",))} | {
        Request(GET, ("15001", str(number))) for number in CHOSEN_LIGHTS
    }
    # Everything else was without content: only confirmations and refusals.
    assert {(message.code, message.content) for message in gateway.confirmations} == {(0, b"")}


@pytest.mark.parametrize("code", [POST, PUT, DELETE, FETCH, PATCH, IPATCH])
def test_the_simulator_notices_every_request(gateway, code):
    """Otherwise the test above would prove nothing."""
    identity, key = register(gateway)
    path = ("15001", "65537")

    def encode(number, token):
        header = coap.encode_header(Kind.CONFIRM, code, number, token)
        change = b'\xff{"3311":[{"5850":1}]}'
        return header + coap.encode_options(coap.encode_path(path)) + change

    async def scenario():
        with Connection(gateway.address, gateway.port, identity, key) as connection:
            await connection.connect(5)
            return await Session(connection, code).ask(encode)

    assert asyncio.run(scenario()).code == simulator.NOT_ALLOWED
    assert gateway.requests[-1] == Request(code, path)
