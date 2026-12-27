"""An invented gateway with some lights, for the demo and the tests.

It speaks DTLS and CoAP like a real one. So the demo uses the same program as a real home, from the
pairing to the message. It records every request, and the tests use this to prove that nothing else
was ever sent.

One thread does everything, because OpenSSL is not made for several threads with one connection.
"""

import ctypes
import hashlib
import json
import queue
import random
import secrets
import socket
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from types import TracebackType
from typing import Self

from home_control_room.collectors.tradfri import openssl
from home_control_room.collectors.tradfri.client import DEVICES
from home_control_room.collectors.tradfri.coap import (
    BLOCK,
    CONTENT,
    EMPTY,
    END_OF_OPTIONS,
    ETAG,
    GET,
    PATH,
    Block,
    InvalidMessage,
    Kind,
    Message,
    decode,
    encode_block,
    encode_header,
    encode_options,
)
from home_control_room.collectors.tradfri.dtls import CIPHER, MAX_PACKET
from home_control_room.collectors.tradfri.lights import (
    BRIGHTNESS,
    FULL,
    IS_ON,
    IS_REACHABLE,
    LAMPS,
    NAME,
)
from home_control_room.collectors.tradfri.pairing import (
    CREATED,
    FIRST_IDENTITY,
    NEW_KEY,
    OUR_KEY,
    OUR_NAME,
    POST,
)
from home_control_room.collectors.tradfri.settings import ChosenLight

SECURITY_CODE = "Invented1234Code"  # not a real one
CHANGE_INTERVAL = 90.0  # seconds
WAKE_INTERVAL = 0.05  # seconds
MAX_VISITORS = 20
BAD_REQUEST, UNAUTHORIZED, NOT_FOUND, NOT_ALLOWED = 0x80, 0x81, 0x84, 0x85


def simulated_devices() -> dict[int, dict]:
    """Lights in the rooms of the simulated humidity sensors. All values are invented."""
    return {
        65536: _device(65536, "Invented remote control", kind=0),
        65537: _lamp(65537, "Ceiling", is_on=1, brightness=152),
        65538: _lamp(65538, "Reading lamp", is_on=0, brightness=60),
        65539: _lamp(65539, "Bedside lamp", is_on=1, brightness=254, is_reachable=0),
        65540: _lamp(65540, "Mirror", is_on=1),
        65541: _device(65541, "Invented plug", kind=3) | {"3312": [{IS_ON: 1, "9003": 0}]},
    }


CHOSEN_LIGHTS = {
    65537: ChosenLight("living_room", "Ceiling"),
    65538: ChosenLight("living_room", "Reading lamp"),
    65539: ChosenLight("bedroom", "Bedside lamp"),
    65540: ChosenLight("bathroom", "Mirror"),
}


def _device(number: int, name: str, *, kind: int, is_reachable: int = 1) -> dict:
    return {
        "3": {"0": "Invented", "1": "Invented model", "2": "", "3": "1.0"},
        "5750": kind,
        NAME: name,
        "9003": number,
        IS_REACHABLE: is_reachable,
    }


def _lamp(
    number: int, name: str, *, is_on: int, brightness: int | None = None, is_reachable: int = 1
) -> dict:
    lamp = {IS_ON: is_on, "9003": 0}
    if brightness is not None:
        lamp[BRIGHTNESS] = brightness
    return _device(number, name, kind=2, is_reachable=is_reachable) | {LAMPS: [lamp]}


@dataclass(frozen=True, slots=True)
class Request:
    code: int
    path: tuple[str, ...]


def _hello_in(packet: bytes) -> bytes | None:
    """Return the random bytes with which a client begins a connection, or None. They stay the same
    if it repeats the packet."""
    is_hello = packet[:1] == b"\x16" and packet[3:5] == bytes(2) and packet[13:14] == b"\x01"
    return packet[27:59] if is_hello else None


class _Visitor:
    """The connection with one client. OpenSSL reads and writes in memory, not in the network."""

    def __init__(self, library: object, context: int) -> None:
        self._library = library
        self.ssl = library.SSL_new(context)
        self.arrived = library.BIO_new(library.BIO_s_mem())
        self.to_send = library.BIO_new(library.BIO_s_mem())
        if not (self.ssl and self.arrived and self.to_send):
            raise MemoryError
        library.SSL_set_bio(self.ssl, self.arrived, self.to_send)  # SSL_free frees both
        self.hello: bytes | None = None  # see `_hello_in`
        self.identity: str | None = None  # known when the connection is open
        self.last: tuple[int, list[bytes]] | None = None  # number of a request, and our answer
        self.next_number = secrets.randbelow(0x10000)

    def free(self) -> None:
        self._library.SSL_free(self.ssl)


class Simulator:
    """A gateway on a free port. Use it in a `with` block."""

    def __init__(
        self,
        *,
        address: str = "127.0.0.1",
        port: int = 0,
        change_interval: float | None = CHANGE_INTERVAL,  # None: changes only on request
    ) -> None:
        self.devices = simulated_devices()
        self.requests: list[Request] = []
        self.keys: dict[str, str] = {}  # by identity; who was paired
        self.block_size = 1024
        self.sends_versions = False  # nobody knows whether a real gateway does
        self._library = openssl.load()
        self._visitors: dict[tuple[str, int], _Visitor] = {}
        self._buffer = ctypes.create_string_buffer(MAX_PACKET)
        # OpenSSL only has its address, so it must live as long as the simulator.
        self._callback = openssl.SERVER_KEY(self._give_key)
        self._change_interval = change_interval
        self._error: BaseException | None = None
        self._stopped = threading.Event()
        self._tasks: queue.SimpleQueue[tuple[Callable[[], None], threading.Event]] = (
            queue.SimpleQueue()
        )
        self._thread = threading.Thread(target=self._run, name="gateway", daemon=True)
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._socket.bind((address, port))
        self._socket.settimeout(WAKE_INTERVAL)
        self.address, self.port = self._socket.getsockname()

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(
        self,
        error_type: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._stopped.set()
        self._thread.join()
        self._socket.close()
        if self._error is not None and error is None:
            raise self._error

    def _run(self) -> None:
        library = self._library
        context = library.SSL_CTX_new(library.DTLS_server_method())
        try:
            library.SSL_CTX_ctrl(context, openssl.SET_MIN_VERSION, openssl.DTLS_1_2, None)
            library.SSL_CTX_set_cipher_list(context, f"{CIPHER}:@SECLEVEL=0".encode())
            library.SSL_CTX_set_psk_server_callback(context, self._callback)
            self._serve(context)
        except Exception as error:
            self._error = error
        finally:
            self._free_visitors()
            library.SSL_CTX_free(context)

    def _serve(self, context: int) -> None:
        next_change = time.monotonic() + (self._change_interval or 0)
        while not self._stopped.is_set():
            try:
                packet, client = self._socket.recvfrom(65535)
            except TimeoutError:
                packet = None
            if packet:
                for one in self.arriving(packet):
                    self._handle(context, one, client)
            while not self._tasks.empty():
                task, is_done = self._tasks.get()
                task()
                is_done.set()
            if self._change_interval is not None and time.monotonic() >= next_change:
                next_change = time.monotonic() + self._change_interval
                self._change_something()

    def _change_something(self) -> None:
        number = random.choice([n for n, device in self.devices.items() if LAMPS in device])  # noqa: S311
        lamp = self.devices[number][LAMPS][0]
        lamp[IS_ON] = 1 - lamp[IS_ON]
        if BRIGHTNESS in lamp:
            lamp[BRIGHTNESS] = random.randint(1, FULL)  # noqa: S311

    # The tests replace these two, to lose and repeat packets.

    def arriving(self, packet: bytes) -> Iterable[bytes]:
        return [packet]

    def leaving(self, packet: bytes) -> Iterable[bytes]:
        return [packet]

    def in_own_thread(self, task: Callable[[], None]) -> None:
        """Everything that touches a connection must run there. Wait until it is done."""
        is_done = threading.Event()
        self._tasks.put((task, is_done))
        if not is_done.wait(5):
            raise TimeoutError("the simulator does not run")

    def forget_connections(self) -> None:
        """Like after a restart. The clients get no message about it."""
        self.in_own_thread(self._free_visitors)

    def _free_visitors(self) -> None:
        while self._visitors:
            self._visitors.popitem()[1].free()

    def _give_key(self, connection: int, identity: int, key: int, key_size: int) -> int:
        found = self._key_of(ctypes.string_at(identity).decode(errors="replace")).encode()
        if len(found) > key_size:
            return 0
        ctypes.memmove(key, found, len(found))
        return len(found)  # 0 if nobody has this name

    def _key_of(self, identity: str) -> str:
        return SECURITY_CODE if identity == FIRST_IDENTITY else self.keys.get(identity, "")

    def _handle(self, context: int, packet: bytes, client: tuple[str, int]) -> None:
        library = self._library
        library.ERR_clear_error()
        visitor = self._visitors.get(client)
        hello = _hello_in(packet)
        if visitor and hello and hello != visitor.hello:
            # Another client got the port of one that went away without a word (RFC 6347, 4.2.8).
            self._visitors.pop(client).free()
            visitor = None
        if visitor is None:
            if len(self._visitors) >= MAX_VISITORS:
                self._visitors.pop(next(iter(self._visitors))).free()
            visitor = self._visitors[client] = _Visitor(library, context)
            visitor.hello = hello
        library.BIO_write(visitor.arrived, packet, len(packet))
        if visitor.identity is None:
            result = library.SSL_accept(visitor.ssl)
            if result > 0:
                visitor.identity = library.SSL_get_psk_identity(visitor.ssl).decode()
        else:
            while (result := library.SSL_read(visitor.ssl, self._buffer, MAX_PACKET)) > 0:
                for answer in self._answers(visitor, ctypes.string_at(self._buffer, result)):
                    library.SSL_write(visitor.ssl, answer, len(answer))
                    self._send(visitor, client)
        if result <= 0 and library.SSL_get_error(visitor.ssl, result) != openssl.WANT_READ:
            # A client that says goodbye, or one with a wrong key. The latter gets no answer.
            self._visitors.pop(client).free()
            return
        self._send(visitor, client)

    def _send(self, visitor: _Visitor, client: tuple[str, int]) -> None:
        size = self._library.BIO_read(visitor.to_send, self._buffer, MAX_PACKET)
        if size > 0:
            for packet in self.leaving(ctypes.string_at(self._buffer, size)):
                self._socket.sendto(packet, client)

    def _answers(self, visitor: _Visitor, packet: bytes) -> list[bytes]:
        try:
            request = decode(packet, known=(PATH, BLOCK))
        except InvalidMessage:
            return []
        if request.kind != Kind.CONFIRM or request.code == EMPTY:
            return []
        # The answer got lost, so the client repeats its question. Nothing happens a second time.
        if visitor.last is None or visitor.last[0] != request.number:
            path = tuple(value.decode() for number, value in request.options if number == PATH)
            self.requests.append(Request(request.code, path))
            code, content = self.answer(request.code, path, request.content, visitor.identity)
            visitor.last = request.number, self.packets(visitor, request, code, content)
        return visitor.last[1]

    def answer(
        self, code: int, path: tuple[str, ...], content: bytes, identity: str
    ) -> tuple[int, bytes]:
        """Return the code and the content of an answer."""
        if identity == FIRST_IDENTITY:
            if (code, path) != (POST, NEW_KEY):
                return UNAUTHORIZED, b""
            name = json.loads(content)[OUR_NAME]
            if name in self.keys:
                return BAD_REQUEST, b""
            self.keys[name] = secrets.token_urlsafe(12)  # 16 letters and digits
            return CREATED, _json({OUR_KEY: self.keys[name], "9029": "1.0"})
        if code != GET:
            return NOT_ALLOWED, b""
        if path == (DEVICES,):
            return CONTENT, _json(list(self.devices))
        for number, device in self.devices.items():
            if path == (DEVICES, str(number)):
                return CONTENT, _json(device)
        return NOT_FOUND, b""

    def packets(
        self, visitor: _Visitor, request: Message, code: int, content: bytes
    ) -> list[bytes]:
        """Return the packets for one answer: here only one, which is also the confirmation."""
        header = encode_header(Kind.CONFIRMATION, code, request.number, request.token)
        return [header + self.body(request, content)]

    def body(self, request: Message, content: bytes) -> bytes:
        """Return the options and the content, or the part of it that the client wants."""
        number = request.block.number if request.block else 0
        start, end = number * self.block_size, (number + 1) * self.block_size
        options = []
        if self.sends_versions:
            options.append((ETAG, hashlib.sha256(content).digest()[:8]))
        if len(content) > self.block_size:
            block = Block(number, has_more=end < len(content), size=self.block_size)
            options.append((BLOCK, encode_block(block)))
        part = content[start:end]
        return encode_options(options) + (bytes([END_OF_OPTIONS]) + part if part else b"")


def _json(document: Mapping | list) -> bytes:
    return json.dumps(document, separators=(",", ":")).encode()
