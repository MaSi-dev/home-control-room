"""Who may do what. Each endpoint asks for one of the types `AnySession`, `Resident` or `Admin`.

If it changes something, it must also use `sessions.change_by`, which checks again.
"""

import hmac
from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, Request, Response
from fastapi.dependencies.models import Dependant
from psycopg_pool import ConnectionPool

from home_control_room.server import known_devices, sessions
from home_control_room.server.api.guard import SAFE_METHODS
from home_control_room.server.errors import Refused, invalid_fields
from home_control_room.server.login import NewLogin
from home_control_room.server.passwords import Passwords
from home_control_room.server.sessions import Login

COOKIE = "__Host-hcr_session"
DEVICE_COOKIE = "__Host-hcr_device"  # gives no rights, see `known_devices`


def _pool(request: Request) -> ConnectionPool:
    return request.app.state.pool


def _passwords(request: Request) -> Passwords:
    return request.app.state.passwords


def _address(request: Request) -> str:
    """Return the network address of the client, or nothing if it is not known.

    Only a connection through the Unix socket has no address. Nobody but our proxy can reach the
    socket, and the proxy replaces this header. On a port, the header can contain anything.
    """
    if request.client:
        return request.client.host
    addresses = request.headers.getlist("x-forwarded-for")
    return addresses[0] if len(addresses) == 1 else ""


def _device(request: Request) -> str | None:
    return request.cookies.get(DEVICE_COOKIE)


Database = Annotated[ConnectionPool, Depends(_pool)]
PasswordChecks = Annotated[Passwords, Depends(_passwords)]
ClientAddress = Annotated[str, Depends(_address)]
DeviceToken = Annotated[str | None, Depends(_device)]


def only_known_parameters(request: Request) -> None:
    """Refuse parameters in the address that the endpoint does not have, for example a typo."""
    unknown = request.query_params.keys() - _parameters(request.scope["route"].dependant)
    if unknown:
        raise invalid_fields("This address does not have these parameters.", sorted(unknown))


def _parameters(dependant: Dependant) -> set[str]:
    own = {parameter.alias for parameter in dependant.query_params}
    return own.union(*(_parameters(one) for one in dependant.dependencies))


def _any_session(request: Request, pool: Database) -> Login:
    token = request.cookies.get(COOKIE)
    user = None
    if token:
        with pool.connection() as connection:
            user = sessions.use(connection, token)
    if user is None:
        raise sessions.not_logged_in()
    if request.method not in SAFE_METHODS:
        sent = request.headers.get("x-csrf-token", "")
        if not hmac.compare_digest(sent.encode(), sessions.csrf_token(token).encode()):
            raise Refused("csrf", "The header X-CSRF-Token does not fit to the session.")
    return Login(user, token)


def _role(*roles: str) -> Callable[[Login], Login]:
    def check(login: Annotated[Login, Depends(_any_session)]) -> Login:
        sessions.require_role(login.user, *roles)
        return login

    return check


AnySession = Annotated[Login, Depends(_any_session)]  # also with a temporary password
Resident = Annotated[Login, Depends(_role("resident", "admin"))]
Admin = Annotated[Login, Depends(_role("admin"))]


def set_cookies(response: Response, new: NewLogin) -> None:
    for name, token, max_age in (
        (COOKIE, new.token, sessions.MAX_AGE),
        (DEVICE_COOKIE, new.device_token, known_devices.MAX_AGE),
    ):
        age = int(max_age.total_seconds())
        response.set_cookie(
            name, token, max_age=age, path="/", secure=True, httponly=True, samesite="strict"
        )


def delete_session_cookie(response: Response) -> None:
    """The cookie of the device stays. It gives no rights."""
    response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="strict")
