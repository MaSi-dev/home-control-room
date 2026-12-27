"""The encrypted connection to a gateway: DTLS 1.2, which is TLS for single packets (UDP).

The gateway has no certificate. A key that only both sides know is the only proof of who they are,
and it proves both at once: without the right key, nobody gets through the start of the connection.
There is no other way in this file. If something fails, there is no connection, and no data.

The gateway only offers the cipher PSK-AES128-CCM8. OpenSSL rates it as weak, because its checksum
is short (64 bits), and allows it only at the security level 0. This setting is for this connection
only. Nothing weaker gets in with it, because the list contains no other cipher.

OpenSSL is not made for several threads with one connection: a second one could damage the memory.
Everything here runs in the thread of asyncio, and a connection refuses any other thread. No call
waits: if OpenSSL needs a packet first, asyncio waits for it.
"""

import asyncio
import ctypes
import socket
import threading
from collections.abc import Callable
from types import TracebackType
from typing import Self

from home_control_room.collectors.tradfri import openssl

CIPHER = "PSK-AES128-CCM8"
VERSION = "DTLSv1.2"
CHECK_INTERVAL = 0.2  # seconds; how often OpenSSL may look whether it must repeat a packet
MAX_PACKET = 16384  # bytes; more does not fit in one record of DTLS


class GatewayError(Exception):
    """The gateway cannot be used now. The text never contains an address, a key or a name."""


class KeyRefused(GatewayError):
    """The gateway answered, but it does not know our identity, or has another key for it."""


class _Key:
    """Gives OpenSSL the identity and the key when the gateway asks for them."""

    def __init__(self, identity: str, key: str) -> None:
        self._identity = identity.encode() + b"\0"
        self._key = key.encode()
        self.was_used = False

    def give(
        self,
        connection: int | None,
        hint: int | None,
        identity: int,
        identity_size: int,
        key: int,
        key_size: int,
    ) -> int:
        """Write both to the addresses, and return the length of the key. 0 ends the connection."""
        if len(self._identity) > identity_size or len(self._key) > key_size:
            return 0
        ctypes.memmove(identity, self._identity, len(self._identity))
        ctypes.memmove(key, self._key, len(self._key))
        self.was_used = True
        return len(self._key)


class Connection:
    """One connection. Use it in a `with` block, which frees everything at its end."""

    def __init__(self, address: str, port: int, identity: str, key: str) -> None:
        self._openssl = openssl.load()
        self._thread = threading.get_ident()
        self._context: int | None = None
        self._ssl: int | None = None
        self._is_open = False
        self._key = _Key(identity, key)
        # OpenSSL only has the address of this object. Without a reference, Python would delete it.
        self._callback = openssl.CLIENT_KEY(self._key.give)
        self._buffer = ctypes.create_string_buffer(MAX_PACKET)
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self._socket.setblocking(False)
            self._socket.connect((address, port))  # sends nothing, but filters what arrives
            self._create(address, port)
        except OSError as error:
            self.close()
            raise GatewayError(_reason(error)) from None
        except BaseException:
            self.close()
            raise

    def _create(self, address: str, port: int) -> None:
        """Create the objects of OpenSSL. `close` frees those that exist."""
        library = self._openssl
        self._context = _created(library.SSL_CTX_new(library.DTLS_client_method()))
        for command in (openssl.SET_MIN_VERSION, openssl.SET_MAX_VERSION):
            _check(library.SSL_CTX_ctrl(self._context, command, openssl.DTLS_1_2, None))
        _check(library.SSL_CTX_set_cipher_list(self._context, f"{CIPHER}:@SECLEVEL=0".encode()))
        # Old servers do not say that they are safe against an attack from 2009, in which somebody
        # puts own data in front of ours by a second start. That needs a connection of the attacker
        # to the server, so the key. And we never do a second start.
        library.SSL_CTX_set_options(
            self._context, openssl.ALLOW_OLD_SERVER | openssl.NO_RENEGOTIATION
        )
        library.SSL_CTX_set_psk_client_callback(self._context, self._callback)
        self._ssl = _created(library.SSL_new(self._context))
        # 0: the socket still belongs to Python, which closes it.
        wire = _created(library.BIO_new_dgram(self._socket.fileno(), 0))
        library.SSL_set_bio(self._ssl, wire, wire)  # from now on, SSL_free also frees it
        peer = _created(library.BIO_ADDR_new())
        try:
            _check(
                library.BIO_ADDR_rawmake(
                    peer, socket.AF_INET, socket.inet_aton(address), 4, socket.htons(port)
                )
            )
            _check(library.BIO_ctrl(wire, openssl.SET_PEER, 0, peer))  # copies it
        finally:
            library.BIO_ADDR_free(peer)

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        error_type: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    async def connect(self, limit: float) -> None:
        """Agree on the encryption, within a number of seconds.

        Afterwards, the gateway has proved that it knows the key.
        """
        try:
            async with asyncio.timeout(limit):
                while self._call(self._openssl.SSL_connect) is None:
                    await self._wait(CHECK_INTERVAL)
                    # Repeats our last packets if it is time for that. New versions of OpenSSL
                    # also do it in SSL_connect, but the documentation demands this call.
                    if self._openssl.SSL_ctrl(self._ssl, openssl.HANDLE_TIMEOUT, 0, None) < 0:
                        raise GatewayError("no answer in time")
        except (TimeoutError, GatewayError) as error:
            # It may simply stay silent after a wrong key. But if it asked for the key, it is there.
            if self._key.was_used:
                raise KeyRefused("it did not accept our identity and key") from None
            if isinstance(error, TimeoutError):
                raise GatewayError("no answer in time") from None
            raise
        cipher = self._openssl.SSL_CIPHER_get_name(self._openssl.SSL_get_current_cipher(self._ssl))
        version = self._openssl.SSL_get_version(self._ssl)
        if (version, cipher) != (VERSION.encode(), CIPHER.encode()):
            raise GatewayError("the encryption is not the expected one")
        self._is_open = True

    def send(self, data: bytes) -> None:
        """Send one packet. Nobody knows whether it arrives."""
        self._require_open()
        if self._call(self._openssl.SSL_write, data, len(data)) is None:
            raise GatewayError("cannot send")

    async def receive(self) -> bytes:
        """Wait for the next packet. Everything that was not encrypted with the key is ignored."""
        while True:
            self._require_open()
            length = self._call(self._openssl.SSL_read, self._buffer, MAX_PACKET)
            if length is not None:
                return ctypes.string_at(self._buffer, length)
            await self._wait()

    def close(self) -> None:
        """Say goodbye if possible, and free everything. Calling it twice is fine."""
        self._require_own_thread()
        if self._ssl is not None:
            if self._is_open:
                self._openssl.ERR_clear_error()
                self._openssl.SSL_shutdown(self._ssl)  # sends one packet and does not wait
                self._openssl.ERR_clear_error()
            self._openssl.SSL_free(self._ssl)
        if self._context is not None:
            self._openssl.SSL_CTX_free(self._context)
        self._ssl = self._context = None
        self._is_open = False
        self._socket.close()

    def _require_own_thread(self) -> None:
        if threading.get_ident() != self._thread:
            raise RuntimeError("a connection belongs to one thread")

    def _require_open(self) -> None:
        if not self._is_open:
            raise GatewayError("the connection is closed")

    def _call(self, function: Callable[..., int], *arguments: object) -> int | None:
        """Call a function that needs the network. Return None if it needs another packet first."""
        self._require_own_thread()
        if self._ssl is None:
            raise GatewayError("the connection is closed")
        # An old error in this list would be mistaken for one of this call.
        self._openssl.ERR_clear_error()
        result = function(self._ssl, *arguments)
        if result > 0:
            return result
        error = self._openssl.SSL_get_error(self._ssl, result)
        self._openssl.ERR_clear_error()
        if error in (openssl.WANT_READ, openssl.WANT_WRITE):
            return None
        self._is_open = False  # OpenSSL allows nothing but SSL_free now
        raise GatewayError("no connection")

    async def _wait(self, limit: float | None = None) -> None:
        """Wait until a packet is there, or until the limit in seconds."""
        loop = asyncio.get_running_loop()
        arrived = asyncio.Event()
        loop.add_reader(self._socket, arrived.set)
        try:
            await asyncio.wait_for(arrived.wait(), limit)
        except TimeoutError:
            pass
        finally:
            loop.remove_reader(self._socket)


def _created(pointer: int | None) -> int:
    if not pointer:
        raise GatewayError("OpenSSL cannot create a connection")
    return pointer


def _check(result: int) -> None:
    if result <= 0:
        raise GatewayError("OpenSSL refused a setting")


def _reason(error: OSError) -> str:
    return error.strerror or type(error).__name__
