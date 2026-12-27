"""Questions and answers on one connection. All packets with content go through `Session.ask`.

Packets can get lost, arrive twice or in another order. So each question is repeated until the
gateway has confirmed it, and only the answer with the token of this question counts. The gateway
may confirm at once and send the answer later.
"""

import asyncio
import random
import secrets
from collections.abc import Callable
from dataclasses import dataclass

from home_control_room.collectors.tradfri.coap import (
    EMPTY,
    InvalidMessage,
    Kind,
    Message,
    decode,
    encode_empty,
)
from home_control_room.collectors.tradfri.dtls import Connection, GatewayError

PORT = 5684
TOKEN_LENGTH = 4


@dataclass(frozen=True, slots=True)
class Times:
    """All in seconds. Only the tests have other ones."""

    connect: float = 15.0  # enough for four attempts, if packets get lost
    answer: float = 15.0  # with all repetitions
    repeat: float = 2.0  # doubled after each repetition. From the standard


USUAL_TIMES = Times()


class RequestRefused(GatewayError):
    """The gateway answered with an error."""

    def __init__(self, code: str) -> None:
        super().__init__(f"it answered with the error {code}")
        self.code = code


class Session:
    def __init__(
        self,
        connection: Connection,
        allowed: int,
        times: Times = USUAL_TIMES,
    ) -> None:
        """`allowed` is the only code that this session can send."""
        self._connection = connection
        self._allowed = allowed
        self._times = times
        self._number = secrets.randbelow(0x10000)

    async def ask(self, encode: Callable[[int, bytes], bytes]) -> Message:
        """Send one question and return its answer. `encode` gets the number and the token."""
        self._number = (self._number + 1) % 0x10000
        token = secrets.token_bytes(TOKEN_LENGTH)
        packet = encode(self._number, token)
        if packet[1] != self._allowed:
            raise ValueError("this request is not the allowed one")
        try:
            async with asyncio.timeout(self._times.answer):
                return await self._exchange(packet, token)
        except TimeoutError:
            raise GatewayError("no answer in time") from None

    async def _exchange(self, packet: bytes, token: bytes) -> Message:
        # The random part prevents that several programs repeat at the same moment.
        delay: float | None = self._times.repeat * random.uniform(1, 1.5)  # noqa: S311
        while True:
            if delay is not None:
                self._connection.send(packet)
            try:
                async with asyncio.timeout(delay):
                    answer = await self._next(token)
            except TimeoutError:
                delay *= 2
                continue
            if answer is not None:
                return answer
            delay = None  # it was confirmed, so only wait for the answer

    async def _next(self, token: bytes) -> Message | None:
        """Wait for the answer. Return None if the gateway has only confirmed the question."""
        while True:
            try:
                message = decode(await self._connection.receive())
            except InvalidMessage:
                continue
            if message.kind in (Kind.CONFIRM, Kind.ONCE):
                is_ours = message.is_answer and message.token == token
                if message.kind == Kind.CONFIRM:
                    # Something unknown is refused, also a late repetition of an old answer.
                    # Otherwise the gateway would send it again and again.
                    kind = Kind.CONFIRMATION if is_ours else Kind.REFUSAL
                    self._connection.send(encode_empty(kind, message.number))
                if is_ours:
                    return message
            elif message.number == self._number:
                if message.kind == Kind.REFUSAL:
                    raise GatewayError("it refused a question")
                if message.code == EMPTY:
                    return None
                if message.is_answer and message.token == token:
                    return message
