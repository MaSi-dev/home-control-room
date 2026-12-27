"""The encryption, with the real OpenSSL on both sides.

The most important question of each test: does a failure end without a connection and without data?
"""

import asyncio
import contextlib
import ctypes
import errno
import gc
import logging
import socket
import weakref

import pytest
from support.tradfri import QUICK, connect, plain_server, register

from home_control_room.collectors.tradfri import coap, dtls, openssl, simulator
from home_control_room.collectors.tradfri.client import Client
from home_control_room.collectors.tradfri.dtls import Connection, GatewayError, KeyRefused
from home_control_room.collectors.tradfri.session import USUAL_TIMES
from home_control_room.collectors.tradfri.simulator import SECURITY_CODE

FIRST = "Client_identity"
KEY = "InventedKey12345"
FAILS = 0.5  # seconds


def open_connection(port, identity=FIRST, key=SECURITY_CODE, limit=10):
    """Connect, and close again. Use FAILS as the limit if it cannot work."""

    async def scenario():
        with Connection("127.0.0.1", port, identity, key) as connection:
            await connection.connect(limit)

    asyncio.run(scenario())


def read_list(client):
    async def scenario():
        try:
            return await client.device_ids()
        finally:
            client.close()

    return asyncio.run(scenario())


def test_only_this_encryption(gateway, library):
    async def scenario():
        with Connection("127.0.0.1", gateway.port, FIRST, SECURITY_CODE) as connection:
            await connection.connect(10)
            cipher = library.SSL_get_current_cipher(connection._ssl)
            return library.SSL_get_version(connection._ssl), library.SSL_CIPHER_get_name(cipher)

    assert asyncio.run(scenario()) == (b"DTLSv1.2", b"PSK-AES128-CCM8")


def test_a_wrong_key(gateway):
    with pytest.raises(KeyRefused, match="did not accept"):
        open_connection(gateway.port, key="Wrong1234Example", limit=FAILS)
    assert gateway.requests == []


def test_an_unknown_or_forgotten_identity(gateway):
    with pytest.raises(KeyRefused):
        open_connection(gateway.port, "hcr-0000000000000000", KEY, limit=FAILS)
    client = connect(gateway, QUICK)
    assert read_list(client)
    gateway.keys.clear()  # after 6 weeks without use, or a reset
    with pytest.raises(KeyRefused):
        read_list(client)


def test_a_gateway_that_only_pretends(gateway):
    """Somebody else has the address, but not our key. The other side must prove it, too."""
    client = connect(gateway, QUICK)
    for identity in gateway.keys:
        gateway.keys[identity] = "somebody guesses"
    gateway.faults[("15001",)] = [(coap.CONTENT, b"[1]")]
    with pytest.raises(KeyRefused):
        read_list(client)
    assert gateway.requests == []


def test_nobody_at_this_address(library):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as other:
        other.bind(("127.0.0.1", 0))
        port = other.getsockname()[1]
        with pytest.raises(GatewayError, match="no answer in time") as error:
            open_connection(port, limit=FAILS)
        assert not isinstance(error.value, KeyRefused)
    with pytest.raises(GatewayError) as error:  # now the computer refuses the packets
        open_connection(port, limit=FAILS)
    assert not isinstance(error.value, KeyRefused)


def test_no_way_to_this_address(library, monkeypatch):
    def connect(wire, target):
        raise OSError(errno.ENETUNREACH, "no way")

    monkeypatch.setattr(socket.socket, "connect", connect)
    with pytest.raises(GatewayError, match="no way") as error:
        Connection("192.0.2.7", 5684, FIRST, KEY)
    assert error.value.__suppress_context__


@pytest.mark.parametrize("direction", ["lost_arriving", "lost_leaving"])
@pytest.mark.parametrize("number", [0, 1])
def test_a_lost_packet_at_the_start(gateway, direction, number):
    setattr(gateway, direction, {number})
    open_connection(gateway.port)


def test_packets_that_arrive_twice(gateway):
    client = connect(gateway)
    gateway.copies = 3
    assert read_list(client) == list(gateway.devices)
    assert len(gateway.requests) == 1


def test_a_lost_question_and_a_lost_answer(gateway):
    client = connect(gateway)

    async def scenario():
        await client.device_ids()
        gateway.lost_arriving = {gateway._arrived}
        gateway.lost_leaving = {gateway._left}
        try:
            return await client.device_ids()
        finally:
            client.close()

    assert asyncio.run(scenario()) == list(gateway.devices)
    assert len(gateway.requests) == 2  # the gateway recognised the repeated one


@pytest.mark.parametrize("junk", [b"\0", b"junk" * 50, b"\x17\xfe\xfd" + b"\0" * 40])
def test_packets_without_encryption_are_ignored(gateway, junk):
    client = connect(gateway)
    gateway.junk = junk
    assert read_list(client) == list(gateway.devices)


def test_an_answer_without_encryption_is_no_answer(library):
    """Never go on without encryption, also if the other side wants that."""
    seen = []

    def answer(packet):
        seen.append(packet)
        return [b"\x60\x45\x00\x01\xff[1]", b'\xff{"9001":"Hall"}']

    with plain_server(answer) as port:
        client = Client("127.0.0.1", FIRST, KEY, port=port, times=QUICK)
        with pytest.raises(GatewayError):
            read_list(client)
    # We only sent the start of an encrypted connection (record 22), without our name.
    assert seen
    assert all(packet[0] == 22 and FIRST.encode() not in packet for packet in seen)


def handshake(number, kind, body):
    """Return one message of the start of a connection, in its own packet."""
    message = (
        bytes([kind])
        + len(body).to_bytes(3)
        + number.to_bytes(2)
        + bytes(3)
        + len(body).to_bytes(3)
    )
    record = message + body
    return b"\x16\xfe\xfd" + bytes(2) + number.to_bytes(6) + len(record).to_bytes(2) + record


def server_hello(cipher, version=b"\xfe\xfd"):
    """The answer of a simple old server: no extensions at all."""
    hello = version + bytes(32) + b"\0" + cipher + b"\0"
    return [handshake(0, 2, hello), handshake(1, 14, b"")]


def exchange_with_old_server(answers):
    """Return what we send after the first packet."""
    seen = []

    def answer(packet):
        seen.append(packet)
        return answers if len(seen) == 1 else []

    with plain_server(answer) as port, contextlib.suppress(KeyRefused):
        open_connection(port, limit=FAILS)
    return seen[1:]


def test_an_old_server_without_extensions(library):
    """OpenSSL 3 would stop here without ALLOW_OLD_SERVER. A gateway from 2016 may be so old."""
    first, *_ = exchange_with_old_server(server_hello(b"\xc0\xa8"))
    assert first[0] == 22  # we go on
    assert first[13] == 16  # with our identity
    assert FIRST.encode() in first
    assert KEY.encode() not in first
    assert SECURITY_CODE.encode() not in first


@pytest.mark.parametrize(
    "answers",
    [
        server_hello(b"\x00\x2c"),  # PSK without encryption
        server_hello(b"\x00\x00"),
        server_hello(b"\x00\x8c"),  # PSK with another cipher
        server_hello(b"\xc0\xa8", version=b"\xfe\xff"),  # DTLS 1.0
    ],
)
def test_the_server_cannot_choose_something_weaker(library, answers):
    with pytest.raises(GatewayError) as error:
        exchange_with_old_server(answers)
    assert not isinstance(error.value, KeyRefused)


def test_no_data_before_the_start_and_after_the_end(gateway):
    async def scenario():
        connection = Connection("127.0.0.1", gateway.port, FIRST, SECURITY_CODE)
        for _ in range(2):
            with pytest.raises(GatewayError, match="closed"):
                connection.send(b"x")
            with pytest.raises(GatewayError, match="closed"):
                await connection.receive()
            connection.close()
            connection.close()
        with pytest.raises(GatewayError, match="closed"):
            await connection.connect(1)

    asyncio.run(scenario())


def test_the_gateway_says_goodbye(gateway):
    client = connect(gateway)

    async def scenario():
        assert await client.device_ids()
        connection = client._connection
        gateway.in_own_thread(
            lambda: [gateway._library.SSL_shutdown(v.ssl) for v in gateway._visitors.values()]
        )
        gateway.answers_later = True  # so that the goodbye leaves with the next packet
        assert await client.device_ids()
        assert client._connection is not connection
        client.close()

    asyncio.run(scenario())


def test_the_longest_packet(gateway):
    client = connect(gateway)
    gateway.block_size = 8000
    gateway.faults[("15001",)] = [(coap.CONTENT, b"[" + b"1," * 3900 + b"1]")]
    assert read_list(client) == [1] * 3901


# The memory: everything that OpenSSL creates must be freed, also after a failure.

CREATE = {"SSL_CTX_new", "SSL_new", "BIO_new_dgram", "BIO_ADDR_new"}


class CountingLibrary:
    """Passes everything on to OpenSSL and counts what exists. One function can be made to fail."""

    def __init__(self, library, failing=None):
        self._library = library
        self._failing = failing
        self.existing = {name: 0 for name in CREATE}
        self.created = 0

    def __getattr__(self, name):
        function = getattr(self._library, name)
        frees = {
            "SSL_CTX_free": "SSL_CTX_new",
            "SSL_free": "SSL_new",
            "BIO_ADDR_free": "BIO_ADDR_new",
        }

        def call(*arguments):
            if name == self._failing:
                return None if name in CREATE else 0
            result = function(*arguments)
            if name in CREATE:
                self.existing[name] += 1
                self.created += 1
            elif name in frees:
                self.existing[frees[name]] -= 1
            elif name == "SSL_set_bio":  # from now on, it is freed together with the connection
                self.existing["BIO_new_dgram"] -= 1
            return result

        return call


@pytest.fixture
def counting(library, monkeypatch):
    def replace(failing=None):
        counter = CountingLibrary(library, failing)
        monkeypatch.setattr(dtls.openssl, "load", lambda: counter)
        return counter

    return replace


def test_everything_is_freed_after_a_normal_end(gateway, counting):
    counter = counting()
    open_connection(gateway.port)
    assert counter.created == 4
    assert set(counter.existing.values()) == {0}


@pytest.mark.parametrize("key", ["Wrong1234Example", "k" * 5000])
def test_everything_is_freed_after_a_failed_start(gateway, counting, key):
    counter = counting()
    with pytest.raises(GatewayError):
        open_connection(gateway.port, key=key, limit=FAILS)
    assert counter.created == 4
    assert set(counter.existing.values()) == {0}


@pytest.mark.parametrize(
    "name",
    [*sorted(CREATE), "SSL_CTX_ctrl", "SSL_CTX_set_cipher_list", "BIO_ADDR_rawmake", "BIO_ctrl"],
)
def test_everything_is_freed_if_openssl_fails(gateway, counting, name):
    """And there is never a connection with settings that OpenSSL has refused."""
    counter = counting(failing=name)
    with pytest.raises(GatewayError, match="OpenSSL"):
        open_connection(gateway.port)
    assert set(counter.existing.values()) == {0}


def test_everything_is_freed_if_somebody_cancels(gateway, counting):
    counter = counting()

    async def scenario():
        with Connection("127.0.0.1", gateway.port, FIRST, SECURITY_CODE) as connection:
            await connection.connect(10)
            waiting = asyncio.create_task(connection.receive())
            await asyncio.sleep(0.05)
            waiting.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiting

    asyncio.run(scenario())
    assert set(counter.existing.values()) == {0}


def test_another_thread_is_refused(gateway):
    """It could damage the memory, which nobody notices at once."""

    async def scenario():
        with Connection("127.0.0.1", gateway.port, FIRST, SECURITY_CODE) as connection:
            await connection.connect(10)
            for function in (lambda: connection.send(b"x"), connection.close):
                with pytest.raises(RuntimeError, match="belongs to one thread"):
                    await asyncio.to_thread(function)

    asyncio.run(scenario())


def test_the_callback_lives_as_long_as_the_connection(gateway):
    async def scenario():
        with Connection("127.0.0.1", gateway.port, FIRST, SECURITY_CODE) as connection:
            gc.collect()  # would delete a callback without a reference
            await connection.connect(10)

    asyncio.run(scenario())
    connection = Connection("127.0.0.1", gateway.port, FIRST, SECURITY_CODE)
    connection.close()
    reference = weakref.ref(connection)
    del connection
    assert reference() is None  # at once, without a circle of references


@pytest.mark.parametrize(("identity_size", "key_size"), [(3, 100), (4, 3)])
def test_the_key_never_leaves_its_buffer(identity_size, key_size):
    identity, key = ctypes.create_string_buffer(10), ctypes.create_string_buffer(10)
    addresses = ctypes.addressof(identity), ctypes.addressof(key)
    small = dtls._Key("abc", "1234")
    assert small.give(None, None, addresses[0], identity_size, addresses[1], key_size) == 0
    assert identity.raw == key.raw == bytes(10)
    assert not small.was_used
    assert small.give(None, None, addresses[0], 4, addresses[1], 4) == 4
    assert (identity.raw, key.raw) == (b"abc" + bytes(7), b"1234" + bytes(6))


def test_many_connections(gateway):
    """One after the other, half of them with a wrong key, all in one program."""
    identity, key = register(gateway)
    for number in range(60):
        if number % 2:
            open_connection(gateway.port, identity, key)
        else:
            with pytest.raises(GatewayError):
                open_connection(gateway.port, identity, KEY, limit=0.02)


def test_a_new_connection_from_the_port_of_an_old_one(gateway, monkeypatch):
    """It happened by chance in the test above, and then the simulator never answered."""
    identity, key = register(gateway)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as free:
        free.bind(("127.0.0.1", 0))
        address = free.getsockname()

    class SamePort(socket.socket):
        def connect(self, to):
            self.bind(address)
            super().connect(to)

    monkeypatch.setattr(dtls.socket, "socket", SamePort)
    with pytest.raises(GatewayError):
        open_connection(gateway.port, identity, KEY, limit=0.02)
    for _ in range(2):  # the second one follows a connection that was open
        open_connection(gateway.port, identity, key, limit=FAILS)


def test_the_library_is_complete_or_there_is_a_clear_error(library, monkeypatch):
    openssl.load.cache_clear()
    monkeypatch.setattr(openssl, "NAME", "/nowhere/lib{}.so.3")
    with pytest.raises(openssl.SettingsError, match="OpenSSL 3 is missing"):
        openssl.load()
    monkeypatch.undo()
    monkeypatch.setitem(openssl._SSL, "SSL_that_does_not_exist", (None, []))
    with pytest.raises(openssl.SettingsError, match="not complete: libssl"):
        openssl.load()


def test_no_error_and_no_log_contains_the_key(gateway, caplog):
    caplog.set_level(logging.DEBUG)
    connection = Connection("127.0.0.1", gateway.port, FIRST, "Wrong1234Example")
    with pytest.raises(KeyRefused) as error:
        asyncio.run(connection.connect(FAILS))
    connection.close()
    for text in (caplog.text, repr(error.value), repr(connection), repr(connection._key)):
        assert "Wrong1234" not in text
        assert "127.0.0.1" not in text


def test_the_simulator_reports_its_own_errors(gateway, monkeypatch):
    broken = simulator.Simulator(change_interval=None)
    monkeypatch.setattr(broken, "arriving", lambda packet: 1 / 0)
    with pytest.raises(ZeroDivisionError), broken, contextlib.suppress(GatewayError):
        open_connection(broken.port, limit=FAILS)


def test_there_is_time_for_lost_packets():
    # OpenSSL repeats after 1, 3 and 7 seconds.
    assert USUAL_TIMES.connect > 7
