import asyncio
import contextlib
import dataclasses
import logging
import socket
import threading
import time

import pytest

from home_control_room.collectors import publisher as publisher_module
from home_control_room.collectors.publisher import MAX_WAITING, Publisher

TOPIC = "hcr/readings/test"


@pytest.fixture(autouse=True)
def short_times(monkeypatch, caplog):
    monkeypatch.setattr(publisher_module, "CHECK_INTERVAL", 0.01)
    monkeypatch.setattr(publisher_module, "MAX_RETRY_DELAY", 0.02)
    caplog.set_level(logging.INFO)


def create(broker, **options):
    return Publisher(broker.settings, TOPIC, **{"retry_delay": 0.01, "stop_timeout": 2.0} | options)


async def until(condition):
    async with asyncio.timeout(5):
        while not condition():  # noqa: ASYNC110 - any condition, also in other threads
            await asyncio.sleep(0.005)


def lines(broker):
    return [line for topic, line in broker.published if topic == TOPIC]


def test_lines_arrive_in_order(broker):
    async def scenario():
        async with create(broker) as publisher:
            for number in range(50):
                publisher.publish(str(number))
            await until(lambda: len(broker.published) == 50)
            publisher.publish("ä")
            await until(lambda: len(broker.published) == 51)

    asyncio.run(scenario())
    assert lines(broker) == [str(number) for number in range(50)] + ["ä"]


def test_lines_for_another_topic_keep_the_order(broker):
    async def scenario():
        async with create(broker) as publisher:
            assert not publisher.connected
            publisher.publish("1")
            publisher.publish("2", f"{TOPIC}/other")
            publisher.publish("3")
            await until(lambda: len(broker.published) == 3)
            assert publisher.connected

    asyncio.run(scenario())
    assert broker.published == [(TOPIC, "1"), (f"{TOPIC}/other", "2"), (TOPIC, "3")]


def test_only_unix_sockets_are_used(broker, monkeypatch):
    """The sandbox of the service forbids all others, see deploy/govee-collector.service."""
    real_socket = socket.socket

    class UnixOnly(real_socket):
        def __init__(self, family=socket.AF_INET, *arguments, **options):
            if family not in (socket.AF_UNIX, -1):
                raise OSError(97, "Address family not supported by protocol")
            super().__init__(family, *arguments, **options)

    monkeypatch.setattr(socket, "socket", UnixOnly)

    async def scenario():
        async with create(broker) as publisher:
            publisher.publish("line")
            await until(lambda: len(broker.published) == 1)
            publisher.check()  # the task that watches the connection still runs

    asyncio.run(scenario())
    assert lines(broker) == ["line"]


def test_lines_wait_during_an_outage_and_arrive_in_order(broker, caplog):
    broker.stop()

    async def scenario():
        async with create(broker) as publisher:
            publisher.publish("1")
            await asyncio.sleep(0.1)  # many attempts
            publisher.publish("2")
            broker.start()
            await until(lambda: len(broker.published) == 2)
            broker.stop()
            await until(lambda: "readings wait" in caplog.messages[-1].lower())
            publisher.publish("3")
            await asyncio.sleep(0.1)
            broker.start()
            publisher.publish("4")
            await until(lambda: len(broker.published) == 4)

    asyncio.run(scenario())
    assert lines(broker) == ["1", "2", "3", "4"]
    # Each outage is logged once, in spite of many attempts.
    assert [message.partition(" (")[0] for message in caplog.messages] == [
        "no connection to the MQTT broker",
        "connected to the MQTT broker, 2 readings waiting",
        "no connection to the MQTT broker",
        "connected to the MQTT broker, 2 readings waiting",
    ]


def test_unconfirmed_line_is_sent_again_before_the_next_ones(broker):
    broker.confirming = False

    async def scenario():
        async with create(broker) as publisher:
            publisher.publish("1")
            publisher.publish("2")
            await until(lambda: lines(broker) == ["1"])
            await asyncio.sleep(0.05)
            assert lines(broker) == ["1"]  # the second one waits for the confirmation
            broker.confirming = True
            broker.drop_connections()
            await until(lambda: len(broker.published) == 3)

    asyncio.run(scenario())
    assert lines(broker) == ["1", "1", "2"]


def test_broker_that_never_confirms_is_replaced(broker, caplog, monkeypatch):
    """It still accepts connections and answers pings."""
    monkeypatch.setattr(publisher_module, "CONFIRM_TIMEOUT", 0.05)
    broker.confirming = False

    async def scenario():
        async with create(broker) as publisher:
            publisher.publish("1")
            publisher.publish("2")
            await until(lambda: broker.logins >= 4)
            assert set(lines(broker)) == {"1"}
            broker.confirming = True
            await until(lambda: "2" in lines(broker))
            await asyncio.sleep(0.2)
            assert lines(broker).count("2") == 1  # confirmed, so the connection stays

    asyncio.run(scenario())
    # Logged once, in spite of many attempts.
    assert [message.partition(",")[0] for message in caplog.messages] == [
        "connected to the MQTT broker",
        "no connection to the MQTT broker (a reading was not confirmed). Readings wait in memory",
        "connected to the MQTT broker",
    ]


def test_quiet_connection_is_not_replaced(broker, monkeypatch):
    monkeypatch.setattr(publisher_module, "CONFIRM_TIMEOUT", 0.05)

    async def scenario():
        async with create(broker) as publisher:
            publisher.publish("1")
            await asyncio.sleep(0.2)
            publisher.publish("2")
            await until(lambda: len(broker.published) == 2)

    asyncio.run(scenario())
    assert broker.logins == 1


def test_busy_broker_does_not_stop_the_collector(broker):
    """Linux lets a blocking connection wait until the broker has time for it."""
    broker.stop()

    async def scenario():
        async with create(broker, stop_timeout=0.1) as publisher:
            longest = 0.0
            for _ in range(20):
                before = time.monotonic()
                await asyncio.sleep(0.01)
                longest = max(longest, time.monotonic() - before)
            publisher.check()
        return longest

    waiting = []
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(str(broker.path))
        listener.listen(0)  # and nobody accepts
        for _ in range(3):
            client = socket.socket(socket.AF_UNIX)
            client.setblocking(False)
            waiting.append(client)
            with contextlib.suppress(OSError):
                client.connect(str(broker.path))
        # Ends the test if the publisher waits.
        timer = threading.Timer(2, listener.close)
        timer.start()
        longest = asyncio.run(scenario())
        timer.cancel()
        for client in waiting:
            client.close()
    broker.path.unlink()
    assert longest < 1


def test_network_connection_is_opened_outside_of_asyncio(broker, monkeypatch):
    settings = dataclasses.replace(broker.settings, is_socket=False)

    def slow_connection(address, timeout):
        assert timeout <= 5
        time.sleep(0.3)
        raise TimeoutError("timed out")

    monkeypatch.setattr(socket, "create_connection", slow_connection)

    async def scenario():
        async with Publisher(settings, TOPIC, stop_timeout=0.01):
            before = time.monotonic()
            await asyncio.sleep(0.05)
            assert time.monotonic() - before < 0.2

    asyncio.run(scenario())


def test_oldest_lines_are_dropped_when_too_many_wait(broker, caplog):
    broker.stop()

    async def scenario():
        async with create(broker, max_waiting=3) as publisher:
            for number in range(10):
                publisher.publish(str(number))
            broker.start()
            await until(lambda: len(broker.published) == 3)

    asyncio.run(scenario())
    assert lines(broker) == ["7", "8", "9"]
    assert sum("Dropping the oldest" in message for message in caplog.messages) == 1
    assert "7 readings were dropped during the outage" in caplog.messages


def test_readings_of_six_hours_fit_into_memory():
    assert MAX_WAITING >= 6 * 60 * 10


def test_clean_stop_waits_for_the_last_lines(broker):
    async def scenario():
        async with create(broker) as publisher:
            for number in range(20):
                publisher.publish(str(number))

    asyncio.run(scenario())
    assert len(lines(broker)) == 20


def test_clean_stop_does_not_wait_for_the_next_attempt(broker, monkeypatch):
    monkeypatch.setattr(publisher_module, "MAX_RETRY_DELAY", 60)
    broker.stop()

    async def scenario():
        async with create(broker, retry_delay=60) as publisher:
            publisher.publish("line")
            await asyncio.sleep(0.05)
            broker.start()

    asyncio.run(scenario())
    assert lines(broker) == ["line"]


def test_clean_stop_without_a_broker_is_short_and_reports_the_loss(broker, caplog):
    broker.stop()

    async def scenario():
        async with create(broker, stop_timeout=0.1) as publisher:
            publisher.publish("1")
            publisher.publish("2")

    async def limited():
        async with asyncio.timeout(1):
            await scenario()

    asyncio.run(limited())
    assert caplog.messages[-1] == "stopped with 2 readings that did not reach the broker"


def test_stop_by_cancelling_still_delivers(broker):
    """Ctrl+C and systemd stop the collector in this way."""

    async def work():
        async with create(broker) as publisher:
            publisher.publish("line")
            await asyncio.sleep(60)

    async def scenario():
        task = asyncio.create_task(work())
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert asyncio.all_tasks() == {asyncio.current_task()}

    asyncio.run(scenario())
    assert lines(broker) == ["line"]


def test_wrong_password_is_logged_once_without_the_password(broker, caplog):
    settings = dataclasses.replace(broker.settings, password="wrong password")  # noqa: S106

    async def scenario():
        async with Publisher(settings, TOPIC, retry_delay=0.01, stop_timeout=0.1) as publisher:
            publisher.publish("private line")
            await until(lambda: broker.logins >= 3)

    asyncio.run(scenario())
    assert broker.published == []
    assert caplog.messages[0] == (
        "no connection to the MQTT broker (Not authorized). Readings wait in memory"
    )
    assert len(caplog.messages) == 2  # the other one is about the stop
    assert "wrong password" not in caplog.text
    assert "private line" not in caplog.text


def test_refused_line_is_reported_and_does_not_block(broker, caplog):
    broker.refused_topics.add(TOPIC)

    async def scenario():
        async with create(broker) as publisher:
            publisher.publish("private line")
            await until(lambda: "refused" in caplog.text)
            broker.refused_topics.clear()
            publisher.publish("next")

    asyncio.run(scenario())
    assert lines(broker) == ["next"]
    assert "the MQTT broker refused a reading: Not authorized" in caplog.messages
    assert "private line" not in caplog.text


def test_broken_background_task_is_reported_by_check(broker, monkeypatch):
    async def scenario():
        publisher = create(broker, stop_timeout=0.01)
        monkeypatch.setattr(publisher, "_open_connection", lambda: 1 / 0)
        async with publisher:
            await until(publisher._connection.done)
            with pytest.raises(ZeroDivisionError):
                publisher.check()

    asyncio.run(scenario())
