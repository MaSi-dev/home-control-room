"""A very small MQTT broker on a Unix socket for tests. It knows only what our programs use."""

import contextlib
import shutil
import socket
import tempfile
import threading
import time
from pathlib import Path

from home_control_room.mqtt import BrokerSettings

CONNECT, PUBLISH, PUBACK, SUBSCRIBE, PINGREQ, DISCONNECT = 1, 3, 4, 8, 12, 14


class FakeBroker:
    """Records published messages, and delivers messages until they are confirmed."""

    def __init__(self):
        # The path of a Unix socket must be short, and pytest's folders are not.
        self._folder = Path(tempfile.mkdtemp(prefix="hcr", dir="/tmp"))
        self.path = self._folder / "mqtt.sock"
        self.settings = BrokerSettings(str(self.path), True, "tester", "right password")
        self.logins = 0  # attempts, also with a wrong password
        self.published = []
        self.confirming = True  # confirm published messages
        self.refused_topics = set()
        self.refuse_subscription = False
        self.topics = []  # of all subscriptions
        self.subscribed = False  # there is a lasting subscription. Without it, nothing waits
        self.waiting = {}  # message ID: (topic, payload), for a subscriber
        self.confirmed = []  # payloads that the subscriber confirmed
        self._deliveries = 0
        self._lock = threading.RLock()
        self._listener = None
        self._connections = []
        self._subscriber = None
        self._clean = False  # the subscriber wants no lasting subscription

    def start(self):
        self._listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._listener.bind(str(self.path))
        self._listener.listen()
        threading.Thread(target=self._accept, args=[self._listener], daemon=True).start()

    def stop(self):
        """Disappear without a goodbye, like a killed broker."""
        with self._lock:
            listener, self._listener, self._subscriber = self._listener, None, None
            if listener:
                self.path.unlink()
                # `close` alone would not wake up the thread that waits in `accept`.
                with_ignored_errors(listener.shutdown, socket.SHUT_RDWR)
                listener.close()
            self.drop_connections()

    def drop_connections(self):
        with self._lock:
            for connection in self._connections:
                with_ignored_errors(connection.shutdown, socket.SHUT_RDWR)
            self._connections.clear()

    def close(self):
        self.stop()
        shutil.rmtree(self._folder)

    def deliver(self, *payloads, topic="hcr/readings/test"):
        """Send these messages to the subscriber, now or as soon as it is back.

        Like a real broker, this forgets them if nobody has subscribed yet.
        """
        with self._lock:
            if not self.subscribed:
                return
            for payload in payloads:
                self._deliveries += 1
                self.waiting[self._deliveries] = (topic, payload)
                if self._subscriber:
                    self._send_message(self._deliveries, topic, payload)

    def _accept(self, listener):
        while True:
            try:
                connection, _ = listener.accept()
            except OSError:
                return
            with self._lock:
                self._connections.append(connection)
            threading.Thread(target=self._serve, args=[connection], daemon=True).start()

    def _serve(self, connection):
        try:
            with connection, connection.makefile("rb") as stream:
                version = None
                while first := stream.read(1):
                    kind = first[0] >> 4
                    body = Body(stream.read(read_length(stream)))
                    with self._lock:
                        if kind == CONNECT:
                            version = self._log_in(connection, body)
                            if version is None:
                                return
                        elif kind == PUBLISH:
                            self._receive(connection, body, version)
                        elif kind == PUBACK:
                            message = self.waiting.pop(body.number(), None)
                            if message is not None:
                                self.confirmed.append(message[1])
                        elif kind == SUBSCRIBE:
                            self._subscribe(connection, body)
                        elif kind == PINGREQ:
                            connection.sendall(b"\xd0\x00")
                        elif kind == DISCONNECT:
                            return
        except OSError:
            pass
        finally:
            with self._lock:
                if self._subscriber is connection:
                    self._subscriber = None
                    if self._clean:
                        self._forget_subscription()

    def _log_in(self, connection, body):
        self.logins += 1
        body.text()  # the name of the protocol
        version = body.byte()
        clean = bool(body.byte() & 2)
        body.number()  # keepalive
        if version == 5:
            body.skip_properties()
        body.text()  # client ID
        correct = (body.text(), body.text()) == (self.settings.username, "right password")
        refusal = 0x87 if version == 5 else 5
        answer = bytes([0, 0 if correct else refusal]) + (b"\x00" if version == 5 else b"")
        if correct:
            self._clean = clean
            if clean:
                self._forget_subscription()
        connection.sendall(bytes([0x20, len(answer)]) + answer)
        return version if correct else None

    def _receive(self, connection, body, version):
        topic = body.text()
        message_id = body.number()
        if version == 5:
            body.skip_properties()
        if topic in self.refused_topics:
            connection.sendall(b"\x40\x03" + message_id.to_bytes(2, "big") + b"\x87")
            return
        self.published.append((topic, body.rest().decode()))
        if self.confirming:
            connection.sendall(b"\x40\x02" + message_id.to_bytes(2, "big"))

    def _subscribe(self, connection, body):
        message_id = body.number()
        codes = b""
        while body.has_more():
            self.topics.append(body.text())
            body.byte()  # the options
            codes += b"\x80" if self.refuse_subscription else b"\x01"
        answer = message_id.to_bytes(2, "big") + codes
        connection.sendall(bytes([0x90, len(answer)]) + answer)
        if not self.refuse_subscription:
            self._subscriber = connection
            self.subscribed = True
            for message_id, message in self.waiting.items():
                self._send_message(message_id, *message)

    def _forget_subscription(self):
        self.subscribed = False
        self.waiting.clear()

    def _send_message(self, message_id, topic, payload):
        topic = topic.encode()
        body = len(topic).to_bytes(2, "big") + topic + message_id.to_bytes(2, "big") + payload
        length = bytes([len(body) & 127 | 128, len(body) >> 7])
        with_ignored_errors(self._subscriber.sendall, b"\x32" + length + body)


class Body:
    """Reads the fields of one MQTT packet."""

    def __init__(self, data):
        self._data = data
        self._position = 0

    def take(self, count):
        self._position += count
        return self._data[self._position - count : self._position]

    def byte(self):
        return self.take(1)[0]

    def number(self):
        return int.from_bytes(self.take(2), "big")

    def text(self):
        return self.take(self.number()).decode()

    def skip_properties(self):
        self.take(self.byte())

    def has_more(self):
        return self._position < len(self._data)

    def rest(self):
        return self._data[self._position :]


def read_length(stream):
    length = shift = 0
    while True:
        byte = stream.read(1)[0]
        length |= (byte & 127) << shift
        if byte < 128:
            return length
        shift += 7


def with_ignored_errors(function, *arguments):
    with contextlib.suppress(OSError):  # the other side may be gone already
        function(*arguments)


def wait_until(condition, seconds=5):
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, "it did not happen in time"
        time.sleep(0.01)
