"""Tickets, their history and the limits of the rooms.

Each change is one transaction, together with its entry in the history and in the audit log.
`by` is the user who does it. The worker opens and closes tickets as the system, see
`humidity_check`.
"""

from collections.abc import Mapping
from datetime import datetime, timedelta
from decimal import Decimal

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from home_control_room.server import audit, sessions
from home_control_room.server.errors import Refused, invalid_fields
from home_control_room.server.humidity import Limits
from home_control_room.server.sessions import Login

# From the opening until the target time.
TARGETS = {
    "critical": timedelta(hours=4),
    "high": timedelta(hours=8),
    "medium": timedelta(hours=24),
    "low": timedelta(hours=72),
}
MAX_COMMENT = 2000

STATES = {"open": "status <> 'closed'", "closed": "status = 'closed'", "all": "true"}

_TICKETS = """
    SELECT tickets.id, number, room_id, rooms.name AS room, status, priority, assignee_id,
        display_name AS assignee, opened_at, closed_at, version, open_above::float8,
        close_below::float8, minutes, highest_humidity::float8, now() AS now
    FROM tickets JOIN rooms ON rooms.id = room_id LEFT JOIN users ON users.id = assignee_id
"""
_HISTORY = """
    SELECT ticket_history.id, time, actor_id, display_name AS actor, kind, changes, text
    FROM ticket_history LEFT JOIN users ON users.id = actor_id
    WHERE ticket_id = %s ORDER BY ticket_history.id
"""

# In the audit log, an entry of the history has the name `ticket.` and this.
_ACTIONS = {
    "opened": "opened",
    "changed": "changed",
    "comment": "commented",
    "closed": "closed",
}


def page(connection: psycopg.Connection, state: str, *, limit: int, before: int | None) -> list:
    """Return the newest tickets, or those before the ticket with the ID `before`."""
    with connection.cursor(row_factory=dict_row) as cursor:
        return cursor.execute(
            f"{_TICKETS} WHERE {STATES[state]} "
            "AND (%(before)s::bigint IS NULL OR tickets.id < %(before)s) "
            "ORDER BY tickets.id DESC LIMIT %(limit)s",
            {"before": before, "limit": limit},
        ).fetchall()


def get(connection: psycopg.Connection, ticket_id: int) -> dict:
    with connection.cursor(row_factory=dict_row) as cursor:
        ticket = cursor.execute(f"{_TICKETS} WHERE tickets.id = %s", [ticket_id]).fetchone()
    if ticket is None:
        raise Refused("not_found", "There is no such ticket.")
    return ticket


def history(connection: psycopg.Connection, ticket_id: int) -> list[dict]:
    """Return the entries in the order in which they were made."""
    with connection.cursor(row_factory=dict_row) as cursor:
        return cursor.execute(_HISTORY, [ticket_id]).fetchall()


def due_at(ticket: dict) -> datetime:
    return ticket["opened_at"] + TARGETS[ticket["priority"]]


def is_overdue(ticket: dict) -> bool:
    return ticket["status"] != "closed" and ticket["now"] > due_at(ticket)


# --- Changes by people ---


def change(
    connection: psycopg.Connection, by: Login, ticket_id: int, body: Mapping[str, object]
) -> dict:
    """Change `status`, `priority` or `assignee_id`, if `version` is the current one."""
    with sessions.change_by(connection, by, "resident", "admin") as user:
        ticket = _lock(connection, ticket_id)
        if body["version"] != ticket["version"]:
            raise Refused("conflict", "The ticket was changed in the meantime.")
        new = {name: body.get(name, ticket[name]) for name in ("status", "priority", "assignee_id")}
        changes = {
            name: [ticket[name], new[name]]
            for name in ("status", "priority")
            if new[name] != ticket[name]
        }
        if new["assignee_id"] != ticket["assignee_id"]:
            changes["assignee"] = [ticket["assignee"], _name(connection, new["assignee_id"])]
        if not changes:
            return ticket
        if ticket["status"] == "closed":
            raise Refused("conflict", "A closed ticket can only get comments.")
        connection.execute(
            "UPDATE tickets SET status = %(status)s, priority = %(priority)s, "
            "assignee_id = %(assignee_id)s, version = version + 1, "
            "closed_at = CASE WHEN %(status)s = 'closed' THEN now() END WHERE id = %(id)s",
            {**new, "id": ticket_id},
        )
        kind = "closed" if new["status"] == "closed" else "changed"
        _add_entry(connection, ticket, kind, actor=user.id, changes=changes)
        return get(connection, ticket_id)


def comment(connection: psycopg.Connection, by: Login, ticket_id: int, text: str) -> dict:
    """Add a comment. This also works for a closed ticket, and with an old version."""
    with sessions.change_by(connection, by, "resident", "admin") as user:
        ticket = _lock(connection, ticket_id)
        connection.execute("UPDATE tickets SET version = version + 1 WHERE id = %s", [ticket_id])
        _add_entry(connection, ticket, "comment", actor=user.id, text=text)
        return get(connection, ticket_id)


def set_limits(connection: psycopg.Connection, by: Login, room_id: int, limits: Limits) -> None:
    """Change the limits of a room. An open ticket keeps those from its opening."""
    if limits.close_below >= limits.open_above:
        raise invalid_fields(
            "close_below must be lower than open_above.", ["close_below", "open_above"]
        )
    with sessions.change_by(connection, by, "admin") as admin:
        old = connection.execute(
            "SELECT humidity_open_above, humidity_close_below, humidity_minutes FROM rooms "
            "WHERE id = %s FOR NO KEY UPDATE",
            [room_id],
        ).fetchone()
        if old is None:
            raise Refused("not_found", "There is no such room.")
        new = (limits.open_above, limits.close_below, limits.minutes)
        changes = {
            name: [float(before), float(after)] if name != "minutes" else [before, after]
            for name, before, after in zip(
                ("open_above", "close_below", "minutes"), old, new, strict=True
            )
            if before != after
        }
        if not changes:
            return
        connection.execute(
            "UPDATE rooms SET humidity_open_above = %s, humidity_close_below = %s, "
            "humidity_minutes = %s WHERE id = %s",
            [*new, room_id],
        )
        audit.record(
            connection,
            "room.limits_changed",
            actor=admin.id,
            target=f"room:{room_id}",
            details={"changes": changes},
        )


# --- Changes by the system. The caller opens the transaction and has locked the room ---


def lock_open(connection: psycopg.Connection, room_id: int) -> dict | None:
    """Return the open ticket of a room. Nobody else can change it until the end."""
    row = connection.execute(
        "SELECT id FROM tickets WHERE room_id = %s AND status <> 'closed' FOR UPDATE", [room_id]
    ).fetchone()
    return None if row is None else get(connection, row[0])


def last_closed_by_person(
    connection: psycopg.Connection, room_id: int, *, after: datetime, until: datetime
) -> datetime | None:
    """Return when a person last closed a ticket of this room in this time."""
    return connection.execute(
        "SELECT max(closed_at) FROM tickets WHERE room_id = %s AND status = 'closed' "
        "AND closed_at BETWEEN %s AND %s AND EXISTS (SELECT FROM ticket_history "
        "WHERE ticket_id = tickets.id AND kind = 'closed' AND actor_id IS NOT NULL)",
        [room_id, after, until],
    ).fetchone()[0]


def open_for_room(
    connection: psycopg.Connection, room_id: int, limits: Limits, time: datetime, highest: Decimal
) -> dict:
    (ticket_id,) = connection.execute(
        "INSERT INTO tickets (room_id, opened_at, open_above, close_below, minutes, "
        "highest_humidity) VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
        [room_id, time, limits.open_above, limits.close_below, limits.minutes, highest],
    ).fetchone()
    ticket = get(connection, ticket_id)
    _add_entry(connection, ticket, "opened", actor=None, time=time)
    return ticket


def close(connection: psycopg.Connection, ticket: dict, time: datetime) -> None:
    connection.execute(
        "UPDATE tickets SET status = 'closed', closed_at = %s, version = version + 1 WHERE id = %s",
        [time, ticket["id"]],
    )
    changes = {"status": [ticket["status"], "closed"]}
    _add_entry(connection, ticket, "closed", actor=None, time=time, changes=changes)


def set_highest(connection: psycopg.Connection, ticket_id: int, humidity: Decimal) -> None:
    """This is no new version, or people could hardly ever save their own change."""
    connection.execute(
        "UPDATE tickets SET highest_humidity = %s WHERE id = %s", [humidity, ticket_id]
    )


def _lock(connection: psycopg.Connection, ticket_id: int) -> dict:
    """Wait until the worker is done with this ticket, then return it as it is now."""
    connection.execute("SELECT FROM tickets WHERE id = %s FOR UPDATE", [ticket_id])
    return get(connection, ticket_id)


def _name(connection: psycopg.Connection, user_id: int | None) -> str | None:
    """Return the name of a new assignee, who must be active."""
    if user_id is None:
        return None
    row = connection.execute(
        "SELECT display_name FROM users WHERE id = %s AND active", [user_id]
    ).fetchone()
    if row is None:
        raise invalid_fields("The assignee must be an active user.", ["assignee_id"])
    return row[0]


def _add_entry(
    connection: psycopg.Connection,
    ticket: dict,
    kind: str,
    *,
    actor: int | None,
    time: datetime | None = None,
    changes: Mapping[str, object] | None = None,
    text: str | None = None,
) -> None:
    """Add an entry to the history and to the audit log. Only the history gets the text."""
    changes = dict(changes or {})
    connection.execute(
        "INSERT INTO ticket_history (ticket_id, time, actor_id, kind, changes, text) "
        "VALUES (%s, coalesce(%s, now()), %s, %s, %s, %s)",
        [ticket["id"], time, actor, kind, Jsonb(changes), text],
    )
    details = {"number": ticket["number"], "room": ticket["room"]}
    if changes:
        details["changes"] = changes
    audit.record(
        connection,
        f"ticket.{_ACTIONS[kind]}",
        actor=actor,
        target=f"ticket:{ticket['id']}",
        details=details,
    )
