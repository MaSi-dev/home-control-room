"""Write and read the audit log. The database refuses to change or delete an entry."""

from collections.abc import Mapping

import psycopg
from psycopg.pq import TransactionStatus
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

# The default time would be the begin of the transaction, before it has waited for others.
_INSERT = """
    INSERT INTO audit_log (time, actor_id, action, target, details)
    VALUES (clock_timestamp(), %(actor)s, %(action)s, %(target)s, %(details)s)
"""
# The role of the worker may not even name the column with the person.
_INSERT_OF_THE_SYSTEM = """
    INSERT INTO audit_log (time, action, target, details)
    VALUES (clock_timestamp(), %(action)s, %(target)s, %(details)s)
"""


def record(
    connection: psycopg.Connection,
    action: str,
    *,
    actor: int | None,
    target: str | None = None,
    details: Mapping[str, object] | None = None,
) -> None:
    """Add an entry in the same transaction as the change itself.

    `actor` is the ID of a user, or None for the system and the command line. The details must
    never contain passwords, tokens, network addresses or the text of comments.
    """
    if connection.info.transaction_status != TransactionStatus.INTRANS:
        raise RuntimeError("a change and its audit entry must be in one transaction")
    values = {"actor": actor, "action": action, "target": target}
    values["details"] = Jsonb(dict(details or {}))
    connection.execute(_INSERT_OF_THE_SYSTEM if actor is None else _INSERT, values)


def entries(connection: psycopg.Connection, *, limit: int, before: int | None) -> list[dict]:
    """Return the newest entries, or those before the entry with the ID `before`."""
    with connection.cursor(row_factory=dict_row) as cursor:
        return cursor.execute(
            """
            SELECT audit_log.id, time, actor_id, display_name, action, target, details
            FROM audit_log LEFT JOIN users ON users.id = actor_id
            WHERE %(before)s::bigint IS NULL OR audit_log.id < %(before)s
            ORDER BY audit_log.id DESC LIMIT %(limit)s
            """,
            {"before": before, "limit": limit},
        ).fetchall()
