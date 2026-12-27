"""Read from the gateway. Nothing here can change a light.

The gateway has no rights only for reading: with our key, it would also accept changes. So this
client can only send GET, for two kinds of paths: the list of all devices, and one device.
"""

import asyncio
import json

from home_control_room.collectors.tradfri.coap import (
    CONTENT,
    GET,
    Block,
    InvalidMessage,
    code_text,
    encode_get,
)
from home_control_room.collectors.tradfri.dtls import Connection, GatewayError
from home_control_room.collectors.tradfri.session import (
    PORT,
    USUAL_TIMES,
    RequestRefused,
    Session,
    Times,
)

DEVICES = "15001"
NOT_FOUND = "4.04"
MAX_ANSWER = 64_000  # bytes; one device needs about 300
ATTEMPTS = 3  # for an answer that changes while we read its parts


class Client:
    """Opens a connection when it needs one, and keeps it for the next questions."""

    def __init__(
        self,
        address: str,
        identity: str,
        key: str,
        *,
        port: int = PORT,
        times: Times = USUAL_TIMES,
    ) -> None:
        """Only the simulator has another port."""
        self._target = (address, port, identity, key)
        self._times = times
        self._connection: Connection | None = None
        self._session: Session | None = None

    async def device_ids(self) -> list[int]:
        """Return the numbers of all devices, also of those that are no lights."""
        answer = await self._read(DEVICES)
        if not isinstance(answer, list):
            raise GatewayError("its answer is not valid")
        return [number for number in answer if type(number) is int and number >= 0]

    async def device(self, number: int) -> dict | None:
        """Return what the gateway knows about a device, or None if it does not have it."""
        try:
            answer = await self._read(DEVICES, str(int(number)))
        except RequestRefused as error:
            if error.code == NOT_FOUND:
                return None
            raise
        if not isinstance(answer, dict):
            raise GatewayError("its answer is not valid")
        return answer

    def close(self) -> None:
        if self._connection is not None:
            self._connection.close()
        self._connection = self._session = None

    async def _read(self, *path: str) -> object:
        # The gateway may have forgotten a connection that was not used for some time, for example
        # after a restart. We notice this only now, so such a question gets a second try.
        is_new = self._session is None
        try:
            return await self._try_to_read(path)
        except RequestRefused:
            raise
        except GatewayError:
            if is_new:
                raise
        return await self._try_to_read(path)

    async def _try_to_read(self, path: tuple[str, ...]) -> object:
        try:
            session = self._session or await self._connect()
            content = await _get(session, path)
        except RequestRefused:
            raise  # the connection works
        except InvalidMessage:
            self.close()
            raise GatewayError("its answer is not valid") from None
        except (GatewayError, asyncio.CancelledError):
            self.close()
            raise
        try:
            return json.loads(content)
        except (ValueError, RecursionError):
            raise GatewayError("its answer is not valid") from None

    async def _connect(self) -> Session:
        self._connection = Connection(*self._target)
        await self._connection.connect(self._times.connect)
        self._session = Session(self._connection, GET, self._times)
        return self._session


async def _get(session: Session, path: tuple[str, ...]) -> bytes:
    """Return the complete answer. The gateway sends a long one in parts."""
    for _ in range(ATTEMPTS):
        content = await _get_parts(session, path)
        if content is not None:
            return content
    raise GatewayError("its answer changes all the time")


async def _get_parts(session: Session, path: tuple[str, ...]) -> bytes | None:
    """Return None if the parts are from different answers. Together, they could be a state that
    never existed.
    """
    content = b""
    version: tuple[bytes, ...] = ()
    wanted: Block | None = None
    while True:

        def encode(number: int, token: bytes, block: Block | None = wanted) -> bytes:
            return encode_get(path, number, token, block)

        answer = await session.ask(encode)
        if answer.code != CONTENT:
            raise RequestRefused(code_text(answer.code))
        if wanted is None:
            version = answer.version
        elif answer.version != version:
            return None
        part = answer.block
        if part is None and wanted is None:
            return answer.content
        if part is None or part.number != (wanted.number if wanted else 0):
            raise InvalidMessage("another part than the one we asked for")
        if part.has_more and len(answer.content) != part.size:
            raise InvalidMessage("a part with a wrong size")
        if wanted and part.size != wanted.size:
            raise InvalidMessage("the size of the parts has changed")
        content += answer.content
        if len(content) > MAX_ANSWER:
            raise GatewayError("its answer is too large")
        if not part.has_more:
            return content
        wanted = Block(part.number + 1, has_more=False, size=part.size)
