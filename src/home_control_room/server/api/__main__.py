"""Start the API."""

import logging
import os
import sys

import psycopg_pool
import uvicorn

from home_control_room.mqtt import SettingsError
from home_control_room.server.api.app import create_app
from home_control_room.server.api.settings import load_settings
from home_control_room.server.database import connection_options
from home_control_room.server.passwords import Passwords

PORT = 8080
MAX_CONNECTIONS = 5  # to the database, which allows 20 for all programs


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        settings = load_settings(os.environ)
        options = connection_options(os.environ, statement_timeout=10)
    except SettingsError as error:
        logging.error("%s", error)
        return 2
    pool = psycopg_pool.ConnectionPool(
        kwargs=options,
        min_size=1,
        max_size=MAX_CONNECTIONS,
        open=False,
        timeout=5,  # seconds until the answer is "unavailable"
        max_waiting=30,
        # A connection from before a restart of the database is replaced and not used.
        check=psycopg_pool.ConnectionPool.check_connection,
        reconnect_timeout=30,
    )
    app = create_app(pool, Passwords(), origins=settings.origins, web_folder=settings.web_folder)
    uvicorn.run(
        app,
        uds=settings.socket,  # if there is one, the address and the port are not used
        host="0.0.0.0",  # noqa: S104 - only in the demo, see compose.demo.yaml
        port=PORT,
        log_config=None,  # ours, from above
        access_log=False,  # it would contain query strings
        server_header=False,
        proxy_headers=False,  # `access.py` decides when X-Forwarded-For counts
        ws="none",
        timeout_graceful_shutdown=5,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
