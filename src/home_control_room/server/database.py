"""Connect to PostgreSQL."""

from collections.abc import Mapping

from home_control_room.mqtt import read_secret

SCHEMA = "hcr"  # our own schema, so that a restore can replace everything in one step
API_ROLE = "hcr_api"
WORKER_ROLE = "hcr_worker"
# All programs used it before version 5. Older backups still contain rights for it.
OLD_ROLE = "hcr_app"


def connection_options(
    environment: Mapping[str, str], *, statement_timeout: int = 0
) -> dict[str, object]:
    """Return the arguments for `psycopg.connect`.

    The host, user and database come from PGHOST, PGUSER and PGDATABASE, which PostgreSQL's
    own library reads. `statement_timeout` is in seconds, and 0 means no limit.

    The time zone is always UTC, whatever the server or the role has. In another one, Python and
    PostgreSQL count a day with a change to or from summer time as 24 hours.
    """
    return {
        "password": read_secret(environment, "HCR_DB_PASSWORD_FILE"),
        "autocommit": True,  # transactions are opened explicitly where they are needed
        "options": f"-c search_path={SCHEMA} -c timezone=UTC "
        f"-c statement_timeout={statement_timeout}s",
        # Notice within seconds that the database is gone.
        "connect_timeout": 5,
        "keepalives_idle": 10,
        "tcp_user_timeout": 20_000,
    }
