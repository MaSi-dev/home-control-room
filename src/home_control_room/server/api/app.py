"""Put the API together."""

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Collection
from contextlib import asynccontextmanager
from pathlib import Path

import psycopg
from fastapi import APIRouter, Depends, FastAPI
from psycopg_pool import ConnectionPool

from home_control_room.server import known_devices, login_limit, sessions
from home_control_room.server.api import (
    audit_routes,
    room_routes,
    session_routes,
    ticket_routes,
    user_routes,
)
from home_control_room.server.api.access import Database, only_known_parameters
from home_control_room.server.api.answers import add_error_handlers
from home_control_room.server.api.guard import Guard, LimitBody
from home_control_room.server.api.models import ErrorBody, Health
from home_control_room.server.api.new_login import EndOldSession
from home_control_room.server.api.web_app import WebApp
from home_control_room.server.passwords import Passwords

CLEANUP_INTERVAL = 60.0  # seconds

logger = logging.getLogger(__name__)

health_router = APIRouter()


@health_router.get("/health")
def get_health(pool: Database) -> Health:
    with pool.connection(timeout=2) as connection:
        connection.execute("SELECT 1")
    return Health(status="ok")


ROUTERS = (
    session_routes.router,
    room_routes.router,
    ticket_routes.router,
    user_routes.router,
    audit_routes.router,
    health_router,
)


def create_api(
    pool: ConnectionPool | None = None,
    passwords: Passwords | None = None,
    *,
    web_folder: Path | None = None,
    cleanup_interval: float = CLEANUP_INTERVAL,
) -> FastAPI:
    """Return the API without the guard. Without a pool, it can only describe itself."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        pool.open(wait=False)  # start also without a database, and report it in /api/health
        cleaning = asyncio.create_task(_clean_up(pool, cleanup_interval))
        try:
            yield
        finally:
            cleaning.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await cleaning
            await asyncio.to_thread(pool.close)

    app = FastAPI(
        title="Home Control Room",
        version="1",
        # The pages with the documentation load code from other servers.
        openapi_url=None,
        docs_url=None,
        redoc_url=None,
        redirect_slashes=False,
        lifespan=lifespan,
        generate_unique_id_function=lambda route: route.name,
        responses={"default": {"model": ErrorBody}, 422: {"model": ErrorBody}},
        # Off, because it would record the text of errors.
        telemetry={"tracing": False, "metrics": False, "logs": False, "auto_configure": False},
    )
    app.state.pool = pool
    app.state.passwords = passwords
    add_error_handlers(app)
    for router in ROUTERS:
        app.include_router(router, prefix="/api", dependencies=[Depends(only_known_parameters)])
    if pool is not None:
        web_app = WebApp(web_folder)
        app.add_route("/{path:path}", web_app.answer, methods=["GET"], include_in_schema=False)
    return app


def create_app(
    pool: ConnectionPool, passwords: Passwords, *, origins: Collection[str], **options: object
) -> Guard:
    api = LimitBody(create_api(pool, passwords, **options))
    return Guard(EndOldSession(api, pool), origins)


async def _clean_up(pool: ConnectionPool, interval: float) -> None:
    """Delete network addresses, sessions and known devices when they are no longer needed."""

    def delete() -> None:
        with pool.connection() as connection:
            login_limit.delete_old(connection)
            sessions.delete_expired(connection)
            known_devices.delete_expired(connection)

    while True:
        try:
            await asyncio.to_thread(delete)
        except psycopg.Error as error:
            logger.warning("cannot delete old sessions: %s", type(error).__name__)
        await asyncio.sleep(interval)
