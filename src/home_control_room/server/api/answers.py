"""Errors in the format of docs/api.md."""

import logging

import psycopg
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from home_control_room.server.errors import Refused

STATUS = {
    "bad_request": 400,
    "not_logged_in": 401,
    "wrong_login": 401,
    "forbidden": 403,
    "csrf": 403,
    "password_change_required": 403,
    "not_found": 404,
    "username_taken": 409,
    "last_admin": 409,
    "conflict": 409,
    "room_has_open_ticket": 409,
    "invalid": 422,
    "too_many_attempts": 429,
    "unavailable": 503,
}

# Everything else is `invalid`.
_FIELD_CODES = {
    "missing": "required",
    "string_too_short": "too_short",
    "string_too_long": "too_long",
}

logger = logging.getLogger(__name__)


def refusal(error: Refused, *, status: int | None = None) -> JSONResponse:
    body = {"code": error.code, "message": error.message}
    if error.fields:
        body["fields"] = dict(error.fields)
    headers = {} if error.retry_after is None else {"Retry-After": str(error.retry_after)}
    return JSONResponse({"error": body}, status or STATUS[error.code], headers)


def no_answer(error: psycopg.OperationalError) -> JSONResponse:
    logger.warning("the database does not answer: %s", type(error).__name__)
    return refusal(Refused("unavailable", "The database does not answer."))


def unexpected_answer() -> JSONResponse:
    """The guard writes the error to the log."""
    return refusal(Refused("unavailable", "Something unexpected happened."), status=500)


def add_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(Refused)
    async def refused(request: Request, error: Refused) -> JSONResponse:
        return refusal(error)

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, error: RequestValidationError) -> JSONResponse:
        return refusal(_explain(error))

    @app.exception_handler(HTTPException)
    async def from_framework(request: Request, error: HTTPException) -> JSONResponse:
        # An unknown path, or a method that this path does not have.
        if error.status_code in (404, 405):
            return refusal(Refused("not_found", "There is nothing at this address."))
        return refusal(Refused("bad_request", "The request cannot be read."))

    @app.exception_handler(psycopg.OperationalError)
    async def no_database(request: Request, error: psycopg.OperationalError) -> JSONResponse:
        return no_answer(error)

    @app.exception_handler(Exception)
    async def unexpected(request: Request, error: Exception) -> JSONResponse:
        return unexpected_answer()


def _explain(error: RequestValidationError) -> Refused:
    """Never quote the text of the framework: it contains the input, for example a password."""
    fields = {}
    for problem in error.errors():
        place, *names = problem["loc"]
        if place == "path":
            return Refused("not_found", "There is nothing at this address.")
        # The body as a whole: missing, not JSON, or not an object.
        if problem["type"] == "json_invalid" or not names:
            return Refused("bad_request", "The request needs a JSON object.")
        fields[str(names[0])] = _FIELD_CODES.get(problem["type"], "invalid")
    return Refused("invalid", "Some fields are not allowed like this.", fields=fields)
