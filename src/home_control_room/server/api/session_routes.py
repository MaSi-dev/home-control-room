"""/api/session and /api/me"""

from fastapi import APIRouter, Request, Response

from home_control_room.server import login, sessions
from home_control_room.server.api.access import (
    COOKIE,
    AnySession,
    ClientAddress,
    Database,
    DeviceToken,
    PasswordChecks,
    delete_session_cookie,
    set_cookies,
)
from home_control_room.server.api.models import (
    LoginRequest,
    PasswordChangeRequest,
    Session,
    SessionUser,
)
from home_control_room.server.sessions import Login

router = APIRouter()


def _session(current: Login) -> Session:
    return Session(
        user=SessionUser.model_validate(current.user, from_attributes=True),
        csrf_token=sessions.csrf_token(current.token),
    )


@router.post("/session")
def log_in(
    body: LoginRequest,
    request: Request,
    response: Response,
    pool: Database,
    passwords: PasswordChecks,
    address: ClientAddress,
    device_token: DeviceToken,
) -> Session:
    new = login.log_in(
        pool,
        passwords,
        username=body.username,
        password=body.password,
        address=address,
        device_token=device_token,
        old_token=request.cookies.get(COOKIE),
    )
    set_cookies(response, new)
    return _session(new)


@router.get("/session")
def get_session(current: AnySession) -> Session:
    return _session(current)


@router.delete("/session", status_code=204)
def log_out(current: AnySession, response: Response, pool: Database) -> None:
    with pool.connection() as connection:
        login.log_out(connection, current)
    delete_session_cookie(response)


@router.put("/me/password")
def change_own_password(
    body: PasswordChangeRequest,
    current: AnySession,
    response: Response,
    pool: Database,
    passwords: PasswordChecks,
    address: ClientAddress,
    device_token: DeviceToken,
) -> Session:
    new = login.change_password(
        pool,
        passwords,
        current,
        current_password=body.current_password,
        new_password=body.new_password,
        address=address,
        device_token=device_token,
    )
    set_cookies(response, new)
    return _session(new)
