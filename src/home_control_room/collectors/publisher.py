"""Send the lines of a collector to the MQTT broker.

The collector must keep working without a broker, so lines wait in memory during an outage.

The service on the Pi may use only Unix sockets. paho's own loops (`loop`, `loop_start`,
`loop_forever`) open a network socket to wake themselves up, which fails there. So asyncio
watches the connection instead, as in paho's own example for asyncio.
"""

import asyncio
import contextlib
import logging
import socket
from collections import deque
from types import TracebackType
from typing import Self

from paho.mqtt.client import Client
from paho.mqtt.enums import MQTTProtocolVersion

from home_control_room.mqtt import CONNECT_TIMEOUT, PORT, BrokerSettings, create_client

# 10 hours for 10 sensors with one reading per minute. This needs about 2 MB of memory.
MAX_WAITING = 6000
RETRY_DELAY = 1.0  # seconds; doubled after each attempt that fails
MAX_RETRY_DELAY = 30.0  # seconds
CHECK_INTERVAL = 1.0  # seconds
CONFIRM_TIMEOUT = 30.0  # seconds; then the connection is replaced
STOP_TIMEOUT = 3.0  # seconds

logger = logging.getLogger(__name__)


class _Client(Client):
    """Uses a connection that is already open. paho itself would block asyncio to open it."""

    connection: socket.socket | None = None

    def _create_socket(self) -> socket.socket:
        connection, self.connection = self.connection, None
        return connection


class Publisher:
    """Deliver lines in order, one at a time, and keep them until the broker has them."""

    def __init__(
        self,
        settings: BrokerSettings,
        topic: str,
        *,
        max_waiting: int = MAX_WAITING,
        retry_delay: float = RETRY_DELAY,
        stop_timeout: float = STOP_TIMEOUT,
    ) -> None:
        self._settings = settings
        self._topic = topic
        self._max_waiting = max_waiting
        self._retry_delay = retry_delay
        self._stop_timeout = stop_timeout

        self._waiting: deque[tuple[str, str]] = deque()  # topic and line
        # paho has one line that the broker did not confirm yet. paho sends it again after
        # a lost connection.
        self._sending = False
        self._sent_at = 0.0
        self._silent = False  # the broker is connected, but does not confirm this line
        self._connected = False
        self._outage = False  # an outage is logged once, not for each attempt
        self._confirmed = False  # the current connection delivered something
        self._dropped = 0
        self._all_sent = asyncio.Event()
        self._all_sent.set()

        # With MQTT 5 the broker says when it refuses a line. Older versions hide that.
        self._client = create_client(settings, _Client, protocol=MQTTProtocolVersion.MQTTv5)
        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect
        self._client.on_publish = self._on_publish
        self._client.on_socket_open = self._on_socket_open
        self._client.on_socket_close = self._on_socket_close
        self._client.on_socket_register_write = self._on_socket_register_write
        self._client.on_socket_unregister_write = self._on_socket_unregister_write

    async def __aenter__(self) -> Self:
        self._loop = asyncio.get_running_loop()
        self._connection = asyncio.create_task(self._keep_connected())
        return self

    async def __aexit__(
        self,
        error_type: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Give waiting lines a last short chance, then close the connection."""
        if not self._connected:
            # The next attempt may be 30 seconds away. Try now instead.
            await self._stop_connecting()
            self._connection = asyncio.create_task(self._keep_connected())
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(self._stop_timeout):
                await self._all_sent.wait()
        unsent = len(self._waiting) + self._sending
        if unsent:
            logger.warning("stopped with %d readings that did not reach the broker", unsent)
        await self._stop_connecting()
        self._outage = True  # closing the connection now is not an outage
        self._client.disconnect()
        self._client.loop_write()

    @property
    def connected(self) -> bool:
        return self._connected

    def publish(self, line: str, topic: str | None = None) -> None:
        """Queue one line, by default for the topic of the readings. This never waits or fails."""
        if len(self._waiting) >= self._max_waiting:
            self._waiting.popleft()
            self._dropped += 1
            if self._dropped == 1:
                logger.warning(
                    "%d readings are waiting for the MQTT broker. Dropping the oldest ones now",
                    self._max_waiting,
                )
        self._waiting.append((topic or self._topic, line))
        self._all_sent.clear()
        self._send_next()

    def check(self) -> None:
        """Raise the error if the background task failed."""
        if self._connection.done():
            self._connection.result()

    def _send_next(self) -> None:
        if self._connected and not self._sending and self._waiting:
            self._sending = True
            self._sent_at = self._loop.time()
            topic, line = self._waiting.popleft()
            self._client.publish(topic, line, qos=1)

    async def _keep_connected(self) -> None:
        delay = 0.0
        while True:
            await asyncio.sleep(delay)
            delay = min(max(2 * delay, self._retry_delay), MAX_RETRY_DELAY)
            try:
                self._client.connection = await self._open_connection()
                self._client.reconnect()
            except OSError as error:
                self._report_outage(error.strerror or type(error).__name__)
                continue
            while self._client.socket() is not None:
                self._client.loop_misc()  # notices a broker that no longer answers
                self._check_confirmation()
                await asyncio.sleep(CHECK_INTERVAL)
            if self._confirmed:
                self._confirmed = False
                delay = self._retry_delay

    async def _open_connection(self) -> socket.socket:
        if not self._settings.is_socket:  # the collectors in containers use a network
            return await asyncio.to_thread(
                socket.create_connection, (self._settings.address, PORT), CONNECT_TIMEOUT
            )
        connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            # A Unix socket connects at once. If the broker is too busy, a blocking socket would
            # wait without a limit. This one fails at once, and we try again later.
            connection.setblocking(False)
            connection.connect(self._settings.address)
        except OSError:
            connection.close()
            raise
        return connection

    def _check_confirmation(self) -> None:
        """Drop a connection that is alive but does not confirm the line. paho repeats it then."""
        if (
            self._connected
            and self._sending
            and self._loop.time() - self._sent_at >= CONFIRM_TIMEOUT
        ):
            self._silent = True
            self._report_outage("a reading was not confirmed")
            with contextlib.suppress(OSError):  # it may be gone already
                self._client.socket().shutdown(socket.SHUT_RDWR)

    async def _stop_connecting(self) -> None:
        self._connection.cancel()
        # An error of the task was already reported by `check`.
        await asyncio.gather(self._connection, return_exceptions=True)

    def _report_outage(self, reason: object) -> None:
        if not self._outage:
            self._outage = True
            logger.warning("no connection to the MQTT broker (%s). Readings wait in memory", reason)

    # Called by paho. All of this runs in the thread of asyncio.

    def _on_connect(self, client, userdata, flags, reason, properties) -> None:
        if reason.is_failure:
            self._report_outage(reason)  # paho closes the connection
            return
        self._connected = True
        self._sent_at = self._loop.time()  # paho repeats a line that was not confirmed
        if not self._silent:
            self._end_outage()
        self._send_next()

    def _end_outage(self) -> None:
        self._outage = False
        logger.info(
            "connected to the MQTT broker, %d readings waiting", len(self._waiting) + self._sending
        )
        if self._dropped:
            logger.warning("%d readings were dropped during the outage", self._dropped)
            self._dropped = 0

    def _on_disconnect(self, client, userdata, flags, reason, properties) -> None:
        self._connected = False
        self._report_outage(reason)

    def _on_publish(self, client, userdata, message_id, reason, properties) -> None:
        if reason.is_failure:
            logger.warning("the MQTT broker refused a reading: %s", reason)
        self._confirmed = True
        self._sending = False
        if self._silent:
            self._silent = False
            self._end_outage()
        if self._waiting:
            self._send_next()
        else:
            self._all_sent.set()

    def _on_socket_open(self, client: Client, userdata, sock) -> None:
        self._loop.add_reader(sock, client.loop_read)

    def _on_socket_close(self, client: Client, userdata, sock) -> None:
        self._loop.remove_reader(sock)

    def _on_socket_register_write(self, client: Client, userdata, sock) -> None:
        self._loop.add_writer(sock, client.loop_write)

    def _on_socket_unregister_write(self, client: Client, userdata, sock) -> None:
        self._loop.remove_writer(sock)
