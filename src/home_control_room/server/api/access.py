"""Who may do what. Each endpoint asks for one of the three types at the end of this file."""

import hmac
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Annotated

from fastapi import Depends, Request, Response
from psycopg_pool import ConnectionPool

from home_control_room.server import sessions
from home_control_room.server.accounts import User
from home_control_room.server.api.guard import SAFE_METHODS
from home_control_room.server.errors import Refused
from home_control_room.server.passwords import Passwords

COOKIE = "__Host-hcr_session"


def _pool(request: Request) -> ConnectionPool:
    return request.app.state.pool


def _passwords(request: Request) -> Passwords:
    return request.app.state.passwords


def _address(request: Request) -> str:
    # The address of the connection. Headers like X-Forwarded-For can contain anything.
    return request.client.host if request.client else ""


Database = Annotated[ConnectionPool, Depends(_pool)]
PasswordChecks = Annotated[Passwords, Depends(_passwords)]
ClientAddress = Annotated[str, Depends(_address)]


@dataclass(frozen=True, slots=True)
class Login:
    user: User
    token: str = field(repr=False)


def _any_session(request: Request, pool: Database) -> Login:
    token = request.cookies.get(COOKIE)
    user = None
    if token:
        with pool.connection() as connection:
            user = sessions.use(connection, token)
    if user is None:
        raise Refused("not_logged_in", "There is no valid session.")
    if request.method not in SAFE_METHODS:
        sent = request.headers.get("x-csrf-token", "")
        if not hmac.compare_digest(sent.encode(), sessions.csrf_token(token).encode()):
            raise Refused("csrf", "The header X-CSRF-Token does not fit to the session.")
    return Login(user, token)


def _role(*roles: str) -> Callable[[Login], Login]:
    def check(login: Annotated[Login, Depends(_any_session)]) -> Login:
        if login.user.must_change_password:
            raise Refused("password_change_required", "Change the temporary password first.")
        if login.user.role not in roles:
            raise Refused("forbidden", "This needs another role.")
        return login

    return check


AnySession = Annotated[Login, Depends(_any_session)]  # also with a temporary password
Resident = Annotated[Login, Depends(_role("resident", "admin"))]
Admin = Annotated[Login, Depends(_role("admin"))]


def set_cookie(response: Response, token: str) -> None:
    age = int(sessions.MAX_AGE.total_seconds())
    response.set_cookie(
        COOKIE, token, max_age=age, path="/", secure=True, httponly=True, samesite="strict"
    )


def delete_cookie(response: Response) -> None:
    response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="strict")
