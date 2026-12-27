"""Invented gateways for the tests, also those that behave badly."""

import asyncio
import contextlib
import socket
import threading
from dataclasses import replace

from home_control_room.collectors.tradfri import coap, pairing, simulator
from home_control_room.collectors.tradfri.client import Client
from home_control_room.collectors.tradfri.coap import Kind
from home_control_room.collectors.tradfri.session import Times
from home_control_room.collectors.tradfri.simulator import Simulator

# For what must work. OpenSSL repeats its packets after one second, and the computer can be busy.
PATIENT = Times(connect=10, answer=10, repeat=0.05)
# For the tests that wait until a connection fails, or until there is no answer.
QUICK = Times(connect=1, answer=0.5, repeat=0.05)
SHORT_ANSWER = replace(PATIENT, answer=0.5)


class FaultyGateway(Simulator):
    """Loses, repeats and invents packets, and gives wrong answers."""

    def __init__(self):
        super().__init__(change_interval=None)
        self.faults = {}  # path: list of (code, content); each is used once
        self.lost_arriving = set()  # numbers of packets, counted from 0
        self.lost_leaving = set()
        self.copies = 1  # of each packet, in both directions
        self.junk = b""  # sent without encryption before each packet
        self.answers_later = False  # confirms first, and sends the answer in another message
        self.confirmations = []  # what clients sent without content
        self._arrived = self._left = 0

    def arriving(self, packet):
        self._arrived += 1
        return [] if self._arrived - 1 in self.lost_arriving else [packet] * self.copies

    def leaving(self, packet):
        self._left += 1
        if self._left - 1 in self.lost_leaving:
            return []
        return [self.junk] * bool(self.junk) + [packet] * self.copies

    def answer(self, code, path, content, identity):
        if self.faults.get(path):
            return self.faults[path].pop(0)
        return super().answer(code, path, content, identity)

    def _answers(self, visitor, packet):
        if len(packet) == 4:
            self.confirmations.append(coap.decode(packet))
        return super()._answers(visitor, packet)

    def packets(self, visitor, request, code, content):
        if not self.answers_later:
            return super().packets(visitor, request, code, content)
        visitor.next_number = (visitor.next_number + 1) % 0x10000
        header = coap.encode_header(Kind.CONFIRM, code, visitor.next_number, request.token)
        return [
            coap.encode_empty(Kind.CONFIRMATION, request.number),
            header + self.body(request, content),
        ]


def register(gateway, times=PATIENT):
    """Pair with a simulator. Return the identity and its key."""
    identity = pairing.create_identity()
    key = asyncio.run(
        pairing.register(
            gateway.address, simulator.SECURITY_CODE, identity, port=gateway.port, times=times
        )
    )
    return identity, key


def connect(gateway, times=PATIENT):
    """Pair, and return a client that has sent nothing yet."""
    identity, key = register(gateway)
    gateway.requests.clear()
    return Client(gateway.address, identity, key, port=gateway.port, times=times)


@contextlib.contextmanager
def plain_server(answer):
    """Run a server for single packets without encryption. `answer` gets each one."""
    ended = threading.Event()

    def serve():
        while not ended.is_set():
            with contextlib.suppress(TimeoutError):
                packet, client = wire.recvfrom(65535)
                for one in answer(packet):
                    wire.sendto(one, client)

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as wire:
        wire.bind(("127.0.0.1", 0))
        wire.settimeout(0.05)
        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        try:
            yield wire.getsockname()[1]
        finally:
            ended.set()
            thread.join()
