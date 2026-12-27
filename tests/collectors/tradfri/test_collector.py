"""From the answers of the gateway to the messages."""

import asyncio
import json
import logging
from datetime import UTC, datetime

import pytest
from support.tradfri import QUICK, connect

from home_control_room.collectors.publisher import Publisher
from home_control_room.collectors.tradfri import collector as collector_module
from home_control_room.collectors.tradfri.coap import CONTENT
from home_control_room.collectors.tradfri.collector import Collector, run
from home_control_room.collectors.tradfri.settings import ChosenLight
from home_control_room.collectors.tradfri.simulator import CHOSEN_LIGHTS
from home_control_room.mqtt import IKEA_TOPIC

NOW = datetime(2030, 1, 1, 12, tzinfo=UTC)
LIST = ("15001",)


@pytest.fixture(autouse=True)
def log_level(caplog):
    caplog.set_level(logging.INFO)


def warnings(caplog):
    return [record.message for record in caplog.records if record.levelno >= logging.WARNING]


def follow(gateway, scenario, *, lights=CHOSEN_LIGHTS, **options):
    """Run a collector next to the scenario. Return all its messages."""
    client = connect(gateway, QUICK)
    messages = []

    async def until(condition):
        async with asyncio.timeout(10):
            while not condition():  # noqa: ASYNC110 - any condition
                await asyncio.sleep(0.005)

    async def main():
        collector = Collector(
            client,
            lights,
            lambda line: messages.append(json.loads(line)),
            utc_now=lambda: NOW,
            **{"interval": 0.01, "pause": 0.01, "retry_delay": 0.01, **options},
        )
        following = asyncio.create_task(collector.follow())
        try:
            await scenario(until, messages)
        finally:
            following.cancel()
            await asyncio.gather(following, return_exceptions=True)
        assert client._connection is None  # closed

    asyncio.run(main())
    return messages


def wait_for(count):
    async def scenario(until, messages):
        await until(lambda: len(messages) >= count)

    return scenario


def test_one_message_for_each_light(gateway):
    messages = follow(gateway, wait_for(4))[:4]
    time = "2030-01-01T12:00:00.000Z"
    assert messages == [
        {"time": time, "room": "living_room", "light": "Ceiling",
         "on": True, "brightness": 60, "reachable": True},
        {"time": time, "room": "living_room", "light": "Reading lamp",
         "on": False, "brightness": None, "reachable": True},
        {"time": time, "room": "bedroom", "light": "Bedside lamp",
         "on": None, "brightness": None, "reachable": False},
        {"time": time, "room": "bathroom", "light": "Mirror",
         "on": True, "brightness": None, "reachable": True},
    ]  # fmt: skip


def test_only_chosen_lights_are_asked_for(gateway):
    follow(gateway, wait_for(1), lights={65540: ChosenLight("bathroom", "Mirror")})
    assert {request.path for request in gateway.requests} == {LIST, ("15001", "65540")}


def test_a_change_is_in_the_next_round(gateway):
    async def scenario(until, messages):
        await until(lambda: messages)
        gateway.devices[65538]["3311"][0]["5850"] = 1
        await until(lambda: messages[-3]["on"] and messages[-3]["light"] == "Reading lamp")

    follow(gateway, scenario)


def test_one_round_a_minute(gateway):
    async def scenario(until, messages):
        await until(lambda: len(messages) == 4)
        await asyncio.sleep(0.2)
        assert len(messages) == 4
        await until(lambda: len(messages) == 8)

    follow(gateway, scenario, interval=0.4)
    assert collector_module.REPORT_INTERVAL == 60


def test_no_message_if_only_a_part_was_answered(gateway, caplog):
    """A round is complete, or it does not count."""
    gateway.faults[("15001", "65540")] = [(0xA0, b"")] * 3

    async def scenario(until, messages):
        await until(lambda: len(gateway.faults[("15001", "65540")]) == 0)
        assert messages == []
        await until(lambda: len(messages) == 4)

    follow(gateway, scenario, retry_delay=0.05)
    assert warnings(caplog) == [
        "no state of the lights, trying again: it answered with the error 5.00"
    ]


def test_an_outage_is_logged_once_and_reports_nothing(gateway, caplog):
    async def scenario(until, messages):
        await until(lambda: messages)
        gateway.arriving = lambda packet: []
        await until(lambda: warnings(caplog))
        count = len(messages)
        await asyncio.sleep(1.2)  # two more attempts
        assert len(messages) == count
        del gateway.arriving
        await until(lambda: len(messages) > count)

    follow(gateway, scenario)
    assert warnings(caplog) == ["no state of the lights, trying again: no answer in time"]
    assert caplog.text.count("connected to the gateway, following 4 lights") == 2


def test_a_forgotten_key_tells_what_to_do(gateway, caplog):
    async def scenario(until, messages):
        await until(lambda: messages)
        gateway.keys.clear()
        gateway.forget_connections()
        await until(lambda: warnings(caplog))

    follow(gateway, scenario)
    (warning,) = warnings(caplog)
    assert "it did not accept our identity and key" in warning
    assert "deploy/server.sh pair-ikea" in warning


def test_the_waiting_time_grows_and_starts_again_after_success(gateway, monkeypatch):
    monkeypatch.setattr(collector_module, "MAX_RETRY_DELAY", 0.05)
    waits = []
    real_sleep = asyncio.sleep

    async def sleep(seconds):
        waits.append(seconds)
        await real_sleep(0.001)

    async def scenario(until, messages):
        monkeypatch.setattr(collector_module.asyncio, "sleep", sleep)
        gateway.faults[LIST] = [(0xA0, b"")] * 5

        async def wait(condition):
            async with asyncio.timeout(10):
                while not condition():
                    await real_sleep(0.001)

        await wait(lambda: len(messages) >= 4)
        gateway.faults[LIST] = [(0xA0, b"")]
        await wait(lambda: waits.count(0.01) >= 2)

    follow(gateway, scenario, interval=0, pause=0.7)
    failures = [seconds for seconds in waits if seconds != 0.7]
    assert failures == [0.01, 0.02, 0.04, 0.05, 0.05, 0.01]


@pytest.mark.parametrize(
    "answer", [(0x84, b""), (CONTENT, b"{}"), (CONTENT, b'{"9019":1,"3311":[{"5850":"secret"}]}')]
)
def test_a_light_without_a_clear_state(gateway, caplog, answer):
    """The others still count. The log says it once, and does not say which light it is."""
    gateway.faults[("15001", "65537")] = [answer] * 1000
    messages = follow(gateway, wait_for(9))
    assert {message["light"] for message in messages} == {
        "Reading lamp", "Bedside lamp", "Mirror",
    }  # fmt: skip
    (warning,) = warnings(caplog)
    assert "no state for 1 of the lights" in warning
    assert "secret" not in caplog.text


def test_a_removed_light(gateway, caplog):
    del gateway.devices[65537]
    messages = follow(gateway, wait_for(3))
    assert len({message["light"] for message in messages}) == 3
    assert ("15001", "65537") not in {request.path for request in gateway.requests}
    assert len(warnings(caplog)) == 1


def test_the_log_shows_no_habits(gateway, caplog):
    caplog.set_level(logging.DEBUG)

    async def scenario(until, messages):
        await until(lambda: messages)
        gateway.devices[65537][IS_REACHABLE] = 0
        gateway.devices[65538]["3311"][0]["5850"] = 1
        count = len(messages)
        await until(lambda: len(messages) >= count + 8)
        gateway.forget_connections()
        gateway.keys.clear()
        await until(lambda: warnings(caplog))

    follow(gateway, scenario)
    text = "\n".join(record.getMessage() for record in caplog.records if record.name != "asyncio")
    for private in ("room", "Ceiling", "lamp", "Mirror", "655", "127.0", "hcr-", "reachable"):
        assert private not in text


IS_REACHABLE = "9019"


def collect(broker, collector_options, gateway, tmp_path, until):
    """Run the whole program until something is true."""
    client = connect(gateway, QUICK)

    async def main():
        stop = asyncio.Event()
        publisher = Publisher(broker.settings, IKEA_TOPIC)
        collector = Collector(client, CHOSEN_LIGHTS, publisher.publish, **collector_options)
        task = asyncio.create_task(
            run(collector, publisher, stop, healthy_file=tmp_path / "healthy")
        )
        async with asyncio.timeout(10):
            while not until() and not task.done():  # noqa: ASYNC110
                await asyncio.sleep(0.01)
            stop.set()
            return await task

    return asyncio.run(main())


@pytest.fixture
def options(monkeypatch):
    monkeypatch.setattr(collector_module, "CHECK_INTERVAL", 0.01)
    return {"interval": 0.05, "pause": 0.01, "retry_delay": 0.01}


def test_the_states_reach_the_broker(broker, options, gateway, tmp_path):
    healthy = tmp_path / "healthy"
    seen = []

    def until():
        seen.append(healthy.exists())
        return len(broker.published) >= 8

    assert collect(broker, options, gateway, tmp_path, until) is True
    assert {topic for topic, _ in broker.published} == {"hcr/lights/ikea"}
    documents = [json.loads(line) for _, line in broker.published]
    assert {document["light"] for document in documents} == {
        light.name for light in CHOSEN_LIGHTS.values()
    }
    assert any(seen)
    assert not healthy.exists()


def test_the_program_is_healthy_without_a_gateway(broker, options, gateway, tmp_path):
    """Otherwise a gateway that is switched off would stop an update of the server."""
    gateway.faults[LIST] = [(0xA0, b"")] * 10_000
    healthy = tmp_path / "healthy"
    assert collect(broker, options, gateway, tmp_path, healthy.exists) is True
    assert broker.published == []


def test_an_unexpected_error_ends_the_program_without_details(
    broker, options, gateway, tmp_path, monkeypatch, caplog
):
    def fail(device):
        raise KeyError("secret name")

    monkeypatch.setattr(collector_module, "read_state", fail)
    assert collect(broker, options, gateway, tmp_path, lambda: False) is False
    (error,) = [record.message for record in caplog.records if record.levelno == logging.ERROR]
    assert error.startswith("unexpected error: KeyError in test_collector.py, line ")
    assert "secret" not in caplog.text
