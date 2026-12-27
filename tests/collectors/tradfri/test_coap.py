"""The packets, byte by byte, and what happens with broken ones."""

import random

import pytest

from home_control_room.collectors.tradfri.coap import (
    BLOCK,
    Block,
    InvalidMessage,
    Kind,
    Message,
    code_text,
    decode,
    encode_block,
    encode_empty,
    encode_get,
    encode_options,
)


def test_a_question_byte_by_byte():
    packet = encode_get(["15001", "65537"], 0x1234, b"\xaa\xbb")
    # Version 1 and "please confirm", token with 2 bytes; GET; number; token; option 11 with 5
    # bytes; the same option again.
    assert packet == b"\x42\x01\x12\x34\xaa\xbb\xb515001\x0565537"


def test_a_question_for_the_third_part():
    packet = encode_get(["15001"], 1, b"", Block(2, has_more=False, size=64))
    # Option 23 is 12 after the path. Part 2, no "more", and size 2, which means 64 bytes.
    assert packet == b"\x40\x01\x00\x01\xb515001\xc1\x22"


def test_messages_without_content():
    assert encode_empty(Kind.CONFIRMATION, 0x1234) == b"\x60\x00\x12\x34"
    assert encode_empty(Kind.REFUSAL, 0xFFFF) == b"\x70\x00\xff\xff"


def test_an_answer_byte_by_byte():
    # Content type JSON (option 12 with the value 50), then the content.
    message = decode(b"\x62\x45\x12\x34\xaa\xbb\xc1\x32\xff[1]")
    assert message == Message(
        Kind.CONFIRMATION, 0x45, 0x1234, b"\xaa\xbb", ((12, b"\x32"),), b"[1]"
    )
    assert message.is_answer
    assert message.block is None
    assert code_text(message.code) == "2.05"


@pytest.mark.parametrize("length", [0, 1, 12, 13, 14, 268, 269, 270, 1000])
def test_long_options_and_large_numbers(length):
    options = ((2, b"x" * length), (2 + length // 2 * 2, b"y"), (60_000, b""))
    packet = b"\x40\x45\x00\x01" + encode_options(options)
    assert decode(packet).options == options


@pytest.mark.parametrize(
    "block",
    [Block(0, False, 16), Block(0, True, 1024), Block(15, True, 64), Block(70_000, False, 512)],
)
def test_parts_of_an_answer(block):
    packet = b"\x40\x45\x00\x01" + encode_options([(BLOCK, encode_block(block))])
    assert decode(packet).block == block


@pytest.mark.parametrize(
    "packet",
    [
        b"",
        b"\x40\x45\x00",
        b"\x00\x45\x00\x01",  # version 0
        b"\x80\x45\x00\x01",  # version 2
        b"\x49\x45\x00\x01" + 9 * b"x",  # a token with 9 bytes
        b"\x44\x45\x00\x01xxx",  # the token is not complete
        b"\x60\x00\x00\x01x",  # empty, but with something in it
        b"\x41\x00\x00\x01x",
        b"\x40\x45\x00\x01\xff",  # no content after the mark
        b"\x40\x45\x00\x01\x25x",  # an option is not complete
        b"\x40\x45\x00\x01\xd0",  # a large number is not complete
        b"\x40\x45\x00\x01\xe0\x01",
        b"\x40\x45\x00\x01\x0d",
        b"\x40\x45\x00\x01\x0e\xff\xff",
        b"\x40\x45\x00\x01\xf0",  # reserved numbers
        b"\x40\x45\x00\x01\x0f",
        b"\x40\x45\x00\x01\x70",  # option 7 must not be ignored, and we do not know it
    ],
)
def test_broken_packets(packet):
    with pytest.raises(InvalidMessage):
        decode(packet)


@pytest.mark.parametrize(
    "options",
    [[(BLOCK, b"\x07")], [(BLOCK, b"\x00\x00\x00\x00")], [(BLOCK, b""), (BLOCK, b"")]],
)
def test_broken_parts(options):
    message = decode(b"\x40\x45\x00\x01" + encode_options(options))
    with pytest.raises(InvalidMessage):
        _ = message.block


def test_random_bytes_never_do_anything_else():
    """100,000 packets: random ones, and good ones with some wrong bytes."""
    rng = random.Random(20301224)  # noqa: S311
    good = [
        b"\x62\x45\x12\x34\xaa\xbb\xc1\x32\xd1\x0a\x0a\xff[1]",
        encode_get(["15001", "65537"], 7, b"abcd"),
        b"\x40\x45\x00\x01" + encode_options([(4, b"x" * 300), (23, b"\x1a"), (60, b"yy")]),
    ]
    results = {"message": 0, "invalid": 0}
    for number in range(100_000):
        if number % 2:
            packet = bytearray(rng.choice(good))
            for _ in range(rng.randint(1, 4)):
                packet[rng.randrange(len(packet))] = rng.randrange(256)
            packet = bytes(packet[: rng.randint(0, len(packet))] if number % 4 == 1 else packet)
        else:
            packet = rng.randbytes(rng.randint(0, 40))
        try:
            message = decode(packet)
            _ = message.block
            results["message"] += 1
        except InvalidMessage:
            results["invalid"] += 1
    # Both really happened, so the test looks at more than the first byte.
    assert min(results.values()) > 5_000
