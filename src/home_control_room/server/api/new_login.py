"""Every login first ends the session that this browser has, whatever comes of the login.

Another person may be about to log in, and does not know who was here before. So after a login that
fails, nobody is logged in. This is not a part of the endpoint, because a request that cannot be
read never gets there, and an unexpected error is answered outside of it.
"""

import psycopg
from psycopg_pool import ConnectionPool
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from home_control_room.server import login
from home_control_room.server.api.access import COOKIE, delete_session_cookie
from home_control_room.server.api.answers import no_answer, unexpected_answer


class EndOldSession:
    def __init__(self, app: ASGIApp, pool: ConnectionPool) -> None:
        self._app = app
        self._pool = pool

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        is_login = scope["type"] == "http" and (
            (scope["method"], scope["path"]) == ("POST", "/api/session")
        )
        token = Request(scope).cookies.get(COOKIE) if is_login else None
        if not token:
            await self._app(scope, receive, send)
            return

        async def send_without_session(message: Message) -> None:
            if message["type"] == "http.response.start" and message["status"] >= 400:
                empty = Response()
                delete_session_cookie(empty)
                headers = MutableHeaders(scope=message)
                headers.append("Set-Cookie", empty.headers["Set-Cookie"])
            await send(message)

        answer = self._app
        try:
            await run_in_threadpool(login.end_session, self._pool, token)
        except psycopg.OperationalError as error:
            answer = no_answer(error)
        except Exception:
            await unexpected_answer()(scope, receive, send_without_session)
            raise
        await answer(scope, receive, send_without_session)
