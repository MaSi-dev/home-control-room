"""The first and last station of every request: who may ask, and headers for all answers."""

import logging
import traceback
from collections.abc import Collection
from urllib.parse import urlsplit

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from home_control_room.server.api.answers import refusal
from home_control_room.server.errors import Refused

MAX_BODY = 64 * 1024  # bytes
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

POLICY = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self'",
        "img-src 'self' data:",
        "connect-src 'self'",
        "manifest-src 'self'",
        "worker-src 'self'",
        "frame-ancestors 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        "object-src 'none'",
    ]
)
HEADERS = {
    "Content-Security-Policy": POLICY,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}

logger = logging.getLogger(__name__)


class Guard:
    def __init__(self, app: ASGIApp, origins: Collection[str]) -> None:
        self._app = app
        self._origins = frozenset(origins)
        self._hosts = frozenset(urlsplit(origin).netloc for origin in origins)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":  # start and end of the program
            await self._app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.update(HEADERS)
                headers.setdefault("Cache-Control", "no-store")
            await send(message)

        problem = self._problem(scope)
        if problem:
            await refusal(problem)(scope, receive, send_with_headers)
            return
        try:
            await self._app(scope, receive, send_with_headers)
        except Exception as error:  # the answer was already sent, in `answers.py`
            _log(error)

    def _problem(self, scope: Scope) -> Refused | None:
        headers = Headers(scope=scope)
        # Another website can point its own name to this server (DNS rebinding). The browser
        # would then treat us as a part of that website, but it still sends its name.
        hosts = headers.getlist("host")
        if len(hosts) != 1 or hosts[0].lower() not in self._hosts:
            return Refused("bad_request", "This server does not have this name.")
        if scope["method"] not in SAFE_METHODS:
            origins = headers.getlist("origin")
            if len(origins) != 1 or origins[0] not in self._origins:
                return Refused("csrf", "The request comes from another website.")
        return None


class LimitBody:
    """Refuses large requests. It comes after `EndOldSession`, because this also refuses a login."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        length = Headers(scope=scope).get("content-length", "0")
        too_large = not length.isdecimal() or int(length) > MAX_BODY
        if not too_large:
            # Not every endpoint reads the body, and a client does not have to say how large it
            # is. So it is read here, for all of them.
            body, lost = await _read(receive)
            too_large = len(body) > MAX_BODY
        if too_large:
            problem = Refused("bad_request", "The request is too large.")
            await refusal(problem)(scope, receive, send)
            return
        await self._app(scope, _again(body, lost, receive), send)


async def _read(receive: Receive) -> tuple[bytes, Message | None]:
    """Return the body, at most one part more than allowed. The message is a lost connection."""
    body = b""
    while True:
        message = await receive()
        if message["type"] != "http.request":
            return body, message
        body += message.get("body", b"")
        if len(body) > MAX_BODY or not message.get("more_body", False):
            return body, None


def _again(body: bytes, lost: Message | None, receive: Receive) -> Receive:
    """Give the app the body that was already read, and after that whatever really comes."""
    messages = [lost or {"type": "http.request", "body": body, "more_body": False}]

    async def receive_again() -> Message:
        return messages.pop() if messages else await receive()

    return receive_again


def _log(error: Exception) -> None:
    """Log where it happened. The text of an error can contain input, so it is left out."""
    places = "".join(traceback.format_tb(error.__traceback__))
    logger.error("unexpected error: %s\n%s", type(error).__name__, places)
