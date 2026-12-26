"""Introduce this program to the gateway, once.

This is the only module that sends something the gateway keeps: a random name for us. The gateway
answers with a key of our own. Only this connection uses the security code from the label of the
gateway. Afterwards nobody needs the code any more, so it is never saved.
"""

import json
import re
import secrets

from home_control_room.collectors.tradfri.coap import (
    Kind,
    code_text,
    encode_header,
    encode_options,
    encode_path,
)
from home_control_room.collectors.tradfri.dtls import Connection, GatewayError
from home_control_room.collectors.tradfri.session import (
    PORT,
    USUAL_TIMES,
    RequestRefused,
    Session,
    Times,
)
from home_control_room.collectors.tradfri.settings import PREFIX, is_key

POST = 0x02  # 0.02
CREATED = 0x41  # 2.01
NEW_KEY = ("15011", "9063")
OUR_NAME, OUR_KEY = "9090", "9091"  # in the request, and in the answer
FIRST_IDENTITY = "Client_identity"  # the same for every gateway; its key is the security code
NAME_TAKEN = "4.00"

_SECURITY_CODE = re.compile(r"[0-9A-Za-z]{16}")


class NameTaken(GatewayError):
    """The gateway already has a key for this name, and does not tell it again."""


def is_security_code(text: str) -> bool:
    return _SECURITY_CODE.fullmatch(text) is not None


def create_identity() -> str:
    return PREFIX + secrets.token_hex(8)


async def register(
    address: str,
    security_code: str,
    identity: str,
    *,
    port: int = PORT,
    times: Times = USUAL_TIMES,
) -> str:
    """Announce the identity, and return the key for it."""

    def encode(number: int, token: bytes) -> bytes:
        content = json.dumps({OUR_NAME: identity}).encode()
        header = encode_header(Kind.CONFIRM, POST, number, token)
        return header + encode_options(encode_path(NEW_KEY)) + b"\xff" + content

    with Connection(address, port, FIRST_IDENTITY, security_code) as connection:
        await connection.connect(times.connect)
        session = Session(connection, POST, times)
        answer = await session.ask(encode)
    if code_text(answer.code) == NAME_TAKEN:
        raise NameTaken("it already knows this name")
    if answer.code != CREATED:
        raise RequestRefused(code_text(answer.code))
    try:
        key = json.loads(answer.content)[OUR_KEY]
    except (ValueError, TypeError, KeyError, RecursionError):
        key = None
    if not is_key(key):
        raise GatewayError("it sent no valid key")
    return key
