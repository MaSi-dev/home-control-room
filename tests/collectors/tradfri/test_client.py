"""The questions of the client, through the real encryption."""

import asyncio

import pytest
from support.fake_broker import wait_until
from support.tradfri import QUICK, SHORT_ANSWER, connect

from home_control_room.collectors.tradfri.coap import CONTENT
from home_control_room.collectors.tradfri.dtls import GatewayError, KeyRefused
from home_control_room.collectors.tradfri.lights import (
    IS_ON,
    IS_REACHABLE,
    LAMPS,
    LightState,
    read_state,
)
from home_control_room.collectors.tradfri.session import RequestRefused

LIST, LAMP = ("15001",), ("15001", "65537")


def use(client, scenario):
    """Run a scenario with the client, and close it."""

    async def main():
        try:
            return await scenario(client)
        finally:
            client.close()

    return asyncio.run(main())


def test_the_list_and_a_device(gateway):
    async def scenario(client):
        return await client.device_ids(), await client.device(65537), await client.device(7)

    numbers, lamp, missing = use(connect(gateway), scenario)
    assert numbers == [65536, 65537, 65538, 65539, 65540, 65541]
    assert lamp == gateway.devices[65537]
    assert missing is None


def test_answers_in_parts_and_later(gateway):
    client = connect(gateway)
    gateway.block_size = 16
    gateway.answers_later = True
    assert use(client, lambda c: c.device(65537)) == gateway.devices[65537]
    # Each answer was confirmed, so the gateway need not send it again.
    wait_until(lambda: len(gateway.confirmations) == len(gateway.requests))
    assert len(gateway.requests) > 5


@pytest.mark.parametrize("sends_versions", [True, False])
def test_a_light_that_changes_between_two_parts(gateway, sends_versions):
    """If the gateway sends no versions, nobody can notice it. This limit is in decision 0013."""
    client = connect(gateway)
    gateway.block_size = 16
    gateway.sends_versions = sends_versions
    usual = gateway.answer

    def answer(*arguments):
        if len(gateway.requests) == 8:  # after the part with IS_REACHABLE, before that with IS_ON
            gateway.devices[65537][IS_REACHABLE] = 0
            gateway.devices[65537][LAMPS][0][IS_ON] = 0
        return usual(*arguments)

    gateway.answer = answer
    state = read_state(use(client, lambda c: c.device(65537)))
    assert state == LightState(not sends_versions, None if sends_versions else False, None)
    assert len(gateway.requests) == (18 if sends_versions else 10)


def test_all_questions_use_one_connection(gateway):
    async def scenario(client):
        await client.device_ids()
        connection = client._connection
        for _ in range(5):
            await client.device(65537)
        assert client._connection is connection
        assert len(gateway._visitors) == 1

    use(connect(gateway), scenario)


def test_a_restarted_gateway(gateway):
    """It has forgotten our connection, and does not say so."""

    async def scenario(client):
        await client.device_ids()
        gateway.forget_connections()
        return await client.device_ids()

    assert use(connect(gateway, SHORT_ANSWER), scenario) == list(gateway.devices)


def test_a_gateway_that_is_gone(gateway):
    async def scenario(client):
        await client.device_ids()
        gateway.arriving = lambda packet: []
        with pytest.raises(GatewayError, match="no answer in time") as error:
            await client.device_ids()
        assert not isinstance(error.value, KeyRefused)
        assert client._connection is None
        del gateway.arriving
        return await client.device_ids()

    assert use(connect(gateway, QUICK), scenario) == list(gateway.devices)


@pytest.mark.parametrize(
    "content",
    [b"secret name", b"", b'{"a": 1}', b'"secret"', b"5", b"null", b"\xff\xfe", b"[" * 60_000,
     b"[" + b"9" * 5000 + b"]"],
)  # fmt: skip
def test_a_wrong_list(gateway, content):
    client = connect(gateway)
    gateway.faults[LIST] = [(CONTENT, content)] * 100
    with pytest.raises(GatewayError, match="not valid") as error:
        use(client, lambda c: c.device_ids())
    assert "secret" not in str(error.value)


def test_strange_numbers_in_the_list(gateway):
    client = connect(gateway)
    gateway.faults[LIST] = [(CONTENT, b'[1, "2", -3, true, null, 4.5, [6], 7]')]
    assert use(client, lambda c: c.device_ids()) == [1, 7]


@pytest.mark.parametrize("content", [b"[]", b"null", b"secret", b"[1]"])
def test_a_wrong_device(gateway, content):
    client = connect(gateway)
    gateway.faults[LAMP] = [(CONTENT, content)]
    with pytest.raises(GatewayError, match="not valid"):
        use(client, lambda c: c.device(65537))


def test_an_error_of_the_gateway(gateway):
    client = connect(gateway)
    gateway.faults[LAMP] = [(0xA0, b"secret")]
    with pytest.raises(RequestRefused, match=r"the error 5\.00$"):
        use(client, lambda c: c.device(65537))
    assert len(gateway.requests) == 1  # it has answered, so there is no second try


def test_an_endless_answer(gateway):
    client = connect(gateway)
    gateway.faults[LIST] = [(CONTENT, b"x" * 100_000)] * 200
    with pytest.raises(GatewayError, match="too large"):
        use(client, lambda c: c.device_ids())


def test_cancel_closes_the_connection(gateway):
    async def scenario(client):
        await client.device_ids()
        gateway.arriving = lambda packet: []
        question = asyncio.create_task(client.device_ids())
        await asyncio.sleep(0.05)
        question.cancel()
        with pytest.raises(asyncio.CancelledError):
            await question
        assert client._connection is None

    use(connect(gateway), scenario)
