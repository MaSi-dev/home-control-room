"""The language of the gateway: CoAP (RFC 7252), a small relative of HTTP for single packets.

This file can only create a question for a value (GET), and short answers without content. There is
no function that could create a request for a change. It reads everything the gateway may answer.

    1 byte    version (2 bits), kind of the message (2 bits), length of the token (4 bits)
    1 byte    code, as in HTTP: 0.01 is GET, 2.05 is an answer with content
    2 bytes   number of the message, for the confirmation and to notice repeated ones
    0-8 bytes token, the same in the answer as in the question
    options   for example the path; each with the difference to the number of the one before
    0xFF, then the content
"""

from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from enum import IntEnum

VERSION = 1
MAX_TOKEN = 8
END_OF_OPTIONS = 0xFF

EMPTY = 0x00  # 0.00, a message that only confirms or refuses another one
GET = 0x01  # 0.01
CONTENT = 0x45  # 2.05

ETAG = 4  # which version of a value this is
PATH = 11
BLOCK = 23  # "Block2" in RFC 7959: which part of a long answer this is


class Kind(IntEnum):
    CONFIRM = 0  # the other side must confirm it, otherwise it comes again
    ONCE = 1
    CONFIRMATION = 2
    REFUSAL = 3


class InvalidMessage(Exception):
    """This is no message that we can understand."""


@dataclass(frozen=True, slots=True)
class Block:
    """One part of a long answer."""

    number: int
    has_more: bool
    size: int  # bytes of each part but the last


@dataclass(frozen=True, slots=True)
class Message:
    kind: Kind
    code: int
    number: int
    token: bytes
    options: tuple[tuple[int, bytes], ...] = ()
    content: bytes = field(default=b"", repr=False)

    @property
    def is_answer(self) -> bool:
        return self.code >> 5 in (2, 4, 5)

    @property
    def version(self) -> tuple[bytes, ...]:
        """Empty if the gateway does not say it, because it does not have to."""
        return tuple(value for number, value in self.options if number == ETAG)

    @property
    def block(self) -> Block | None:
        values = [value for number, value in self.options if number == BLOCK]
        if not values:
            return None
        if len(values) > 1 or len(values[0]) > 3:
            raise InvalidMessage("wrong part of an answer")
        value = int.from_bytes(values[0])
        size = value & 0b111
        if size == 0b111:  # reserved
            raise InvalidMessage("wrong size of a part")
        return Block(value >> 4, bool(value & 0b1000), 16 << size)


def code_text(code: int) -> str:
    """Return a code as people write it, for example 4.04."""
    return f"{code >> 5}.{code & 0b11111:02}"


def encode_get(path: Iterable[str], number: int, token: bytes, block: Block | None = None) -> bytes:
    """Return a question for a value, or for one more part of it."""
    options = encode_path(path)
    if block is not None:
        options.append((BLOCK, encode_block(block)))
    return encode_header(Kind.CONFIRM, GET, number, token) + encode_options(options)


def encode_empty(kind: Kind, number: int) -> bytes:
    """Return a confirmation or a refusal of the message with this number."""
    return encode_header(kind, EMPTY, number, b"")


# The parts of a message. The pairing and the simulator need them too.


def encode_header(kind: Kind, code: int, number: int, token: bytes) -> bytes:
    if len(token) > MAX_TOKEN:
        raise ValueError("the token is too long")
    return bytes([VERSION << 6 | kind << 4 | len(token), code]) + number.to_bytes(2) + token


def encode_path(path: Iterable[str]) -> list[tuple[int, bytes]]:
    return [(PATH, part.encode()) for part in path]


def encode_block(block: Block) -> bytes:
    size = block.size.bit_length() - 5
    value = block.number << 4 | block.has_more << 3 | size
    return value.to_bytes((value.bit_length() + 7) // 8)


def encode_options(options: Iterable[tuple[int, bytes]]) -> bytes:
    """Encode options, which must be sorted by their number."""
    result = b""
    last = 0
    for number, value in options:
        difference, more_difference = _encode_nibble(number - last)
        length, more_length = _encode_nibble(len(value))
        result += bytes([difference << 4 | length]) + more_difference + more_length + value
        last = number
    return result


def _encode_nibble(value: int) -> tuple[int, bytes]:
    """Return the 4 bits for a number, and the bytes that follow for a large one."""
    if value < 13:
        return value, b""
    if value < 269:
        return 13, (value - 13).to_bytes(1)
    return 14, (value - 269).to_bytes(2)


def decode(data: bytes, known: Collection[int] = (BLOCK,)) -> Message:
    """Read a message. Anything that breaks the rules raises InvalidMessage, and nothing else.

    `known` are the options that the caller understands. An answer contains no path.
    """
    if len(data) < 4:
        raise InvalidMessage("too short")
    if data[0] >> 6 != VERSION:
        raise InvalidMessage("wrong version")
    token_length = data[0] & 0b1111
    if token_length > MAX_TOKEN or len(data) < 4 + token_length:
        raise InvalidMessage("wrong token")
    kind, code, number = Kind(data[0] >> 4 & 0b11), data[1], int.from_bytes(data[2:4])
    if code == EMPTY and len(data) > 4:
        raise InvalidMessage("an empty message with content")
    options, content = _decode_options(data, 4 + token_length, known)
    return Message(kind, code, number, data[4 : 4 + token_length], options, content)


def _decode_options(
    data: bytes, position: int, known: Collection[int]
) -> tuple[tuple[tuple[int, bytes], ...], bytes]:
    options = []
    number = 0
    while position < len(data):
        first = data[position]
        position += 1
        if first == END_OF_OPTIONS:
            if position == len(data):
                raise InvalidMessage("the content is missing")
            return tuple(options), data[position:]
        difference, position = _decode_nibble(first >> 4, data, position)
        length, position = _decode_nibble(first & 0b1111, data, position)
        if position + length > len(data):
            raise InvalidMessage("an option is too long")
        number += difference
        # An odd number means that the option must not be ignored.
        if number % 2 and number not in known:
            raise InvalidMessage("an unknown option that is important")
        options.append((number, data[position : position + length]))
        position += length
    return tuple(options), b""


def _decode_nibble(value: int, data: bytes, position: int) -> tuple[int, int]:
    """Return the number, and the position after the bytes that belong to it."""
    if value < 13:
        return value, position
    if value == 15:
        raise InvalidMessage("a reserved number")
    size, offset = (1, 13) if value == 13 else (2, 269)
    if position + size > len(data):
        raise InvalidMessage("a number is not complete")
    return int.from_bytes(data[position : position + size]) + offset, position + size
