"""One question and its answer, with every trouble that the network can make. Without encryption."""

import asyncio
import itertools
import random

import pytest

from home_control_room.collectors.tradfri import coap
from home_control_room.collectors.tradfri.client import _get
from home_control_room.collectors.tradfri.coap import (
    CONTENT,
    GET,
    Block,
    InvalidMessage,
    Kind,
    encode_block,
    encode_empty,
    encode_get,
    encode_header,
    encode_options,
)
from home_control_room.collectors.tradfri.dtls import GatewayError
from home_control_room.collectors.tradfri.session import RequestRefused, Session, Times

TIMES = Times(answer=0.3, repeat=0.02)
PATH = (coap.PATH, coap.BLOCK)


class Wire:
    """Stands for the encrypted connection. `gateway` gets each packet and returns the answers."""

    def __init__(self, gateway):
        self.sent = []
        self._gateway = gateway
        self._arrived = asyncio.Queue()

    def send(self, packet):
        message = coap.decode(packet, known=PATH)
        self.sent.append(message)
        for answer in self._gateway(message, len(self.sent)) or []:
            self._arrived.put_nowait(answer)

    async def receive(self):
        return await self._arrived.get()


def answer(question, content=b"yes", *, kind=Kind.CONFIRMATION, number=None, token=None,
           code=CONTENT, options=()):  # fmt: skip
    header = encode_header(
        kind,
        code,
        question.number if number is None else number,
        question.token if token is None else token,
    )
    return header + encode_options(options) + (b"\xff" + content if content else b"")


def ask(gateway, times=TIMES):
    """Return the content of the answer, and everything that was sent."""

    async def scenario():
        wire = Wire(gateway)
        content = await _get(Session(wire, GET, times), ("15001",))
        await asyncio.sleep(0)
        return content, wire.sent

    return asyncio.run(scenario())


def test_a_quick_answer():
    content, sent = ask(lambda question, _: [answer(question)])
    assert content == b"yes"
    assert len(sent) == 1


def test_a_lost_question_or_answer_is_repeated():
    content, sent = ask(lambda question, count: [answer(question)] if count == 3 else [])
    assert content == b"yes"
    # The same packet each time, so that the gateway can notice it.
    assert len(sent) == 3
    assert len({(message.number, message.token) for message in sent}) == 1


def test_the_time_between_repetitions_grows():
    async def scenario():
        times = []
        loop = asyncio.get_running_loop()
        wire = Wire(lambda *_: times.append(loop.time()))
        with pytest.raises(GatewayError, match="no answer in time"):
            await Session(wire, GET, Times(answer=0.5, repeat=0.04)).ask(
                lambda number, token: encode_get(["15001"], number, token)
            )
        return times

    times = asyncio.run(scenario())
    pauses = [later - earlier for earlier, later in itertools.pairwise(times)]
    assert 3 <= len(times) <= 5  # after about 0.04, 0.12 and 0.28 seconds
    assert all(second > first for first, second in itertools.pairwise(pauses))


def test_an_answer_that_comes_later_is_confirmed():
    def gateway(question, count):
        if count == 1:
            return [
                encode_empty(Kind.CONFIRMATION, question.number),
                answer(question, kind=Kind.CONFIRM, number=777),
            ]

    content, (_, confirmation) = ask(gateway)
    assert content == b"yes"
    assert (confirmation.kind, confirmation.code, confirmation.number) == (
        Kind.CONFIRMATION, 0, 777,
    )  # fmt: skip


def test_an_answer_that_overtakes_its_confirmation():
    content, sent = ask(
        lambda question, count: [answer(question, kind=Kind.ONCE, number=777)] * (count == 1)
    )
    assert content == b"yes"
    assert len(sent) == 1  # nobody waits for a confirmation of this kind


def test_a_confirmed_question_is_not_repeated_but_has_a_limit():
    sent = []

    def gateway(question, count):
        sent.append(question)
        return [encode_empty(Kind.CONFIRMATION, question.number)]

    with pytest.raises(GatewayError, match="no answer in time"):
        ask(gateway)
    assert len(sent) == 1


def test_a_refused_question():
    with pytest.raises(GatewayError, match="refused"):
        ask(lambda question, _: [encode_empty(Kind.REFUSAL, question.number)])


def test_foreign_and_old_packets_are_no_answer():
    """Also a late repetition of an answer that we already have. It must end some time."""

    def gateway(question, count):
        if count > 1:
            return []
        other = (question.number + 1) % 0x10000
        return [
            answer(question, b"wrong token", token=b"old!"),
            answer(question, b"wrong number", number=other),
            answer(question, b"wrong token", kind=Kind.CONFIRM, number=5, token=b"old!"),
            answer(question, b"a question", kind=Kind.CONFIRM, number=6, code=0x03),
            answer(question, b"wrong kind of code", code=0x03),
            encode_empty(Kind.CONFIRMATION, other),
            encode_empty(Kind.REFUSAL, other),
            encode_empty(Kind.CONFIRM, 7),  # "are you there?"
            b"junk",
            answer(question),
        ]

    content, sent = ask(gateway)
    assert content == b"yes"
    refused = [message.number for message in sent if message.kind == Kind.REFUSAL]
    assert refused == [5, 6, 7]


@pytest.mark.parametrize(("code", "text"), [(0x84, "4.04"), (0x81, "4.01"), (0xA3, "5.03")])
def test_an_error(code, text):
    with pytest.raises(RequestRefused) as error:
        ask(lambda question, _: [answer(question, b"secret name", code=code)])
    assert error.value.code == text
    assert "secret" not in str(error.value)


def part(question, number, more, size=16, content=None, versions=()):
    options = [(coap.ETAG, version) for version in versions]
    options.append((coap.BLOCK, encode_block(Block(number, more, size))))
    content = bytes([65 + number]) * size if content is None else content
    return answer(question, content, options=options)


def test_an_answer_in_parts():
    def gateway(question, count):
        number = question.block.number if question.block else 0
        assert question.block is None or question.block.size == 16
        return [part(question, number, more=number < 2)]

    content, sent = ask(gateway)
    assert content == b"A" * 16 + b"B" * 16 + b"C" * 16
    assert len({message.number for message in sent}) == 3


def in_two_parts(*versions):
    """A gateway that sends these versions one after the other. The letters are different too."""

    def gateway(question, count):
        number = question.block.number if question.block else 0
        version = versions[min(count, len(versions)) - 1]
        letter = version[0][:1] if version else b"-"
        return [part(question, number, number == 0, content=letter * 16, versions=version)]

    return gateway


A, B = (b"a1",), (b"b2",)


@pytest.mark.parametrize(
    ("versions", "content", "questions"),
    [
        ([()], b"-", 2),  # the gateway does not say it
        ([A], b"a", 2),
        ([A, B], b"b", 4),
        ([A, ()], b"-", 4),
        ([(), A], b"a", 4),
        ([A, B, A, B], b"b", 6),
        ([A, A + B, B], b"b", 4),
    ],
)
def test_parts_of_different_answers_are_never_mixed(versions, content, questions):
    result, sent = ask(in_two_parts(*versions))
    assert result == content * 32
    assert len(sent) == questions
    # Each attempt starts with the first part.
    asked = [message.block.number if message.block else 0 for message in sent]
    assert asked == [0, 1] * (questions // 2)


def test_an_answer_that_became_short_while_we_read_it():
    def gateway(question, count):
        if count == 1:
            return [part(question, 0, True, versions=A)]
        return [answer(question, b"short", options=[(coap.ETAG, B[0])])]

    content, sent = ask(gateway)
    assert content == b"short"
    assert len(sent) == 3


def test_an_answer_that_changes_all_the_time():
    asked = []

    def gateway(question, count):
        asked.append(question.number)
        return in_two_parts(*[A, B] * 10)(question, count)

    with pytest.raises(GatewayError, match="changes all the time"):
        ask(gateway)
    assert len(asked) == 6  # three attempts


@pytest.mark.parametrize(
    "gateway",
    [
        lambda q, n: [part(q, 1, True)],  # starts with the second part
        lambda q, n: [part(q, 0, True)],  # the same part forever
        lambda q, n: [part(q, n - 1, n == 1, content=b"short")],
        lambda q, n: [part(q, n - 1, n == 1, size=16 * n)],  # other sizes
        lambda q, n: [part(q, 0, True) if n == 1 else answer(q)],  # suddenly no part
        lambda q, n: [answer(q, options=[(coap.BLOCK, b"\x07")])],
    ],
)
def test_wrong_parts(gateway):
    with pytest.raises(InvalidMessage):
        ask(gateway)


def test_an_answer_without_an_end():
    with pytest.raises(GatewayError, match="too large"):
        ask(lambda question, count: [part(question, count - 1, True, size=1024)])


def test_random_packets_from_the_gateway():
    """Whoever has the key could send anything. We must never crash, and never wait forever."""
    rng = random.Random(20301224)  # noqa: S311

    def gateway(question, count):
        packets = []
        for _ in range(30):
            packet = bytearray(answer(question, options=[(coap.BLOCK, b"\x08")]))
            for _ in range(rng.randint(1, 3)):
                packet[rng.randrange(len(packet))] = rng.randrange(256)
            packets += [bytes(packet), rng.randbytes(rng.randint(0, 30))]
        return packets

    for _ in range(300):
        try:
            content, _ = ask(gateway, Times(answer=0.02, repeat=0.01))
            assert isinstance(content, bytes)
        except (GatewayError, InvalidMessage):
            pass


def test_only_the_allowed_request():
    wire = Wire(lambda *_: [])
    session = Session(wire, 0x02)
    with pytest.raises(ValueError, match="not the allowed one"):
        asyncio.run(session.ask(lambda number, token: encode_get(["15001"], number, token)))
    assert wire.sent == []
