"""/api/session and /api/me"""

from fastapi import APIRouter, Request, Response

from home_control_room.server import login, sessions
from home_control_room.server.accounts import User
from home_control_room.server.api.access import (
    COOKIE,
    AnySession,
    ClientAddress,
    Database,
    PasswordChecks,
    delete_cookie,
    set_cookie,
)
from home_control_room.server.api.models import (
    LoginRequest,
    PasswordChangeRequest,
    Session,
    SessionUser,
)

router = APIRouter()


def _session(user: User, token: str) -> Session:
    return Session(
        user=SessionUser.model_validate(user, from_attributes=True),
        csrf_token=sessions.csrf_token(token),
    )


@router.post("/session")
def log_in(
    body: LoginRequest,
    request: Request,
    response: Response,
    pool: Database,
    passwords: PasswordChecks,
    address: ClientAddress,
) -> Session:
    user, token = login.log_in(
        pool,
        passwords,
        username=body.username,
        password=body.password,
        address=address,
        old_token=request.cookies.get(COOKIE),
    )
    set_cookie(response, token)
    return _session(user, token)


@router.get("/session")
def get_session(current: AnySession) -> Session:
    return _session(current.user, current.token)


@router.delete("/session", status_code=204)
def log_out(current: AnySession, response: Response, pool: Database) -> None:
    with pool.connection() as connection:
        login.log_out(connection, current.user, current.token)
    delete_cookie(response)


@router.put("/me/password")
def change_own_password(
    body: PasswordChangeRequest,
    current: AnySession,
    response: Response,
    pool: Database,
    passwords: PasswordChecks,
    address: ClientAddress,
) -> Session:
    user, token = login.change_password(
        pool,
        passwords,
        current.user,
        current_password=body.current_password,
        new_password=body.new_password,
        address=address,
    )
    set_cookie(response, token)
    return _session(user, token)
