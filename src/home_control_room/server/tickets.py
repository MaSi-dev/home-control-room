"""Tickets, their history and the limits of the rooms.

Each change is one transaction, together with its entry in the history and in the audit log.
`by` is the user who does it. The worker opens and closes tickets as the system, see
`humidity_check`.
"""

from collections.abc import Mapping
from datetime import datetime, timedelta

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from home_control_room.server import audit, rooms, sessions
from home_control_room.server.errors import Refused, invalid_fields
from home_control_room.server.humidity import PAUSE, Limits, Opening
from home_control_room.server.sessions import Login

# From the opening, or the last reopening, until the target time.
TARGETS = {
    "critical": timedelta(hours=4),
    "high": timedelta(hours=8),
    "medium": timedelta(hours=24),
    "low": timedelta(hours=72),
}
MAX_COMMENT = 2000

STATES = {"open": "status <> 'closed'", "closed": "status = 'closed'", "all": "true"}

# The highest humidity since the readings that opened the ticket, also with those that arrived late.
# While the ticket is open, it is calculated each time, so nothing changes without an entry in the
# audit log. The readings are deleted some day, so the closing stores it. If some are already gone,
# the stored value counts.
_HIGHEST_UNTIL = """
    greatest(highest_humidity, (
        SELECT max(humidity) FROM readings
        WHERE readings.room_id = tickets.room_id AND NOT clock_was_wrong
            AND measured_at BETWEEN counts_from AND {}
    ))
"""
_HIGHEST = f"""
    CASE WHEN status = 'closed' THEN highest_humidity
        ELSE {_HIGHEST_UNTIL.format("statement_timestamp()")} END
"""
_TICKETS = f"""
    SELECT tickets.id, number, room_id, rooms.name AS room, status, priority, assignee_id,
        display_name AS assignee, opened_at, reopened_at, closed_at, version, open_above::float8,
        close_below::float8, minutes, {_HIGHEST}::float8 AS highest_humidity,
        statement_timestamp() AS now
    FROM tickets JOIN rooms ON rooms.id = room_id LEFT JOIN users ON users.id = assignee_id
"""  # noqa: S608
_HISTORY = """
    SELECT ticket_history.id, time, actor_id, display_name AS actor, kind, changes, text
    FROM ticket_history LEFT JOIN users ON users.id = actor_id
    WHERE ticket_id = %s ORDER BY ticket_history.id
"""

# What closing changes. `time` can be before the opening if the clock was wrong.
_CLOSING = f"""
    status = 'closed',
    closed_at = greatest(%(time)s, opened_at, reopened_at),
    highest_humidity = {_HIGHEST_UNTIL.format("%(time)s")}
"""

# If the clock was set back, a room can have older readings with a later time than a closing. All
# dry readings after the result are really newer.
AFTER_OLD_ONES = """
    greatest({0}, (
        SELECT max(measured_at) FROM readings
        WHERE room_id = rooms.id AND measured_at > {0} AND NOT clock_was_wrong
            AND humidity < humidity_close_below
    ))
"""

# In the audit log, an entry of the history has the name `ticket.` and this.
_ACTIONS = {
    "opened": "opened",
    "changed": "changed",
    "comment": "commented",
    "closed": "closed",
    "reopened": "reopened",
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


def get_with_history(connection: psycopg.Connection, ticket_id: int) -> dict:
    """Return a ticket with its `history`.

    These are two queries. So the caller must have locked the ticket, or use `read`.
    """
    return get(connection, ticket_id) | {"history": history(connection, ticket_id)}


def read(connection: psycopg.Connection, ticket_id: int) -> dict:
    """Return a ticket with its `history`, both from the same moment."""
    with connection.transaction():
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        return get_with_history(connection, ticket_id)


def due_at(ticket: dict) -> datetime:
    """After a reopening, the time counts again. Otherwise, the ticket would be overdue at once."""
    return (ticket["reopened_at"] or ticket["opened_at"]) + TARGETS[ticket["priority"]]


def is_overdue(ticket: dict) -> bool:
    return ticket["status"] != "closed" and ticket["now"] > due_at(ticket)


# --- Changes by people ---


def change(
    connection: psycopg.Connection, by: Login, ticket_id: int, body: Mapping[str, object]
) -> dict:
    """Change `status`, `priority` or `assignee_id`, if `version` is the current one.

    Return the ticket with its history, exactly as this change leaves it.
    """
    closing = body.get("status") == "closed"
    rows = _rows(connection, ticket_id, with_room=closing)
    with sessions.change_by(connection, by, "resident", "admin", rows=rows) as user:
        ticket = get(connection, ticket_id)
        if body["version"] != ticket["version"]:
            raise Refused("conflict", "The ticket was changed in the meantime.")
        new = {name: body.get(name, ticket[name]) for name in ("status", "priority", "assignee_id")}
        changes = {
            name: [ticket[name], new[name]]
            for name in ("status", "priority")
            if new[name] != ticket[name]
        }
        ids = {}
        if new["assignee_id"] != ticket["assignee_id"]:
            changes["assignee"] = [ticket["assignee"], _name(connection, new["assignee_id"])]
            ids["assignee_id"] = [ticket["assignee_id"], new["assignee_id"]]
        if not changes:
            return get_with_history(connection, ticket_id)
        if ticket["status"] == "closed":
            raise Refused("conflict", "A closed ticket can only get comments or be reopened.")
        (highest,) = connection.execute(
            f"UPDATE tickets SET {_CLOSING if closing else 'status = %(status)s'}, "  # noqa: S608
            "priority = %(priority)s, assignee_id = %(assignee_id)s, version = version + 1 "
            "WHERE id = %(id)s RETURNING highest_humidity::float8",
            {**new, "id": ticket_id, "time": ticket["now"]},
        ).fetchone()
        if closing:
            _reset_room(connection, ticket, ticket["now"], paused_until=ticket["now"] + PAUSE)
        _add_entry(
            connection,
            ticket,
            "closed" if closing else "changed",
            actor=user.id,
            changes=changes,
            ids=ids,
            highest=highest if closing else None,
        )
        return get_with_history(connection, ticket_id)


def comment(connection: psycopg.Connection, by: Login, ticket_id: int, text: str) -> dict:
    """Add a comment. This also works for a closed ticket, and with an old version.

    Return the ticket with its history.
    """
    rows = [("tickets", ticket_id)]
    with sessions.change_by(connection, by, "resident", "admin", rows=rows) as user:
        ticket = get(connection, ticket_id)
        connection.execute("UPDATE tickets SET version = version + 1 WHERE id = %s", [ticket_id])
        _add_entry(connection, ticket, "comment", actor=user.id, text=text)
        return get_with_history(connection, ticket_id)


def reopen(
    connection: psycopg.Connection, by: Login, ticket_id: int, *, version: int, reason: str
) -> dict:
    """Open a closed ticket again, if `version` is the current one and the room has no other.

    Return the ticket with its history.
    """
    rows = _rows(connection, ticket_id, with_room=True)
    with sessions.change_by(connection, by, "resident", "admin", rows=rows) as user:
        ticket = get(connection, ticket_id)
        if version != ticket["version"]:
            raise Refused("conflict", "The ticket was changed in the meantime.")
        if ticket["status"] != "closed":
            raise Refused("conflict", "The ticket is not closed.")
        (has_open_ticket,) = connection.execute(
            "SELECT EXISTS (SELECT FROM tickets WHERE room_id = %s AND status <> 'closed')",
            [ticket["room_id"]],
        ).fetchone()
        if has_open_ticket:
            raise Refused("room_has_open_ticket", "The room has another open ticket.")
        connection.execute(
            "UPDATE tickets SET status = 'in_progress', closed_at = NULL, reopened_at = %s, "
            "version = version + 1 WHERE id = %s",
            [ticket["now"], ticket_id],
        )
        _reset_room(connection, ticket, ticket["now"])
        changes = {"status": ["closed", "in_progress"]}
        _add_entry(connection, ticket, "reopened", actor=user.id, changes=changes, text=reason)
        return get_with_history(connection, ticket_id)


def set_limits(connection: psycopg.Connection, by: Login, room_id: int, limits: Limits) -> dict:
    """Change the limits of a room and return it. An open ticket keeps those from its opening."""
    if limits.close_below >= limits.open_above:
        raise invalid_fields(
            "close_below must be lower than open_above.", ["close_below", "open_above"]
        )
    with sessions.change_by(connection, by, "admin", rows=[("rooms", room_id)]) as admin:
        old = connection.execute(
            "SELECT humidity_open_above, humidity_close_below, humidity_minutes FROM rooms "
            "WHERE id = %s",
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
            return rooms.get(connection, room_id)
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
        return rooms.get(connection, room_id)


# --- Changes by the system. The caller opens the transaction and has locked the room ---


def lock_open(connection: psycopg.Connection, room_id: int) -> dict | None:
    """Return the open ticket of a room. Nobody else can change it until the end."""
    with connection.cursor(row_factory=dict_row) as cursor:
        return cursor.execute(
            "SELECT tickets.id, number, room_id, name AS room, status "
            "FROM tickets JOIN rooms ON rooms.id = room_id "
            "WHERE room_id = %s AND status <> 'closed' FOR UPDATE OF tickets",
            [room_id],
        ).fetchone()


def open_for_room(
    connection: psycopg.Connection, room_id: int, limits: Limits, opening: Opening
) -> dict:
    connection.execute(
        "INSERT INTO tickets (room_id, opened_at, counts_from, open_above, close_below, minutes, "
        "highest_humidity) VALUES (%s, %s, %s, %s, %s, %s, %s)",
        [
            room_id,
            opening.time,
            opening.counts_from,
            limits.open_above,
            limits.close_below,
            limits.minutes,
            opening.highest,
        ],
    )
    ticket = lock_open(connection, room_id)
    _add_entry(connection, ticket, "opened", actor=None, time=opening.time)
    return ticket


def close(connection: psycopg.Connection, ticket: dict, time: datetime) -> None:
    (highest,) = connection.execute(
        f"UPDATE tickets SET {_CLOSING}, version = version + 1 WHERE id = %(id)s "  # noqa: S608
        "RETURNING highest_humidity::float8",
        {"time": time, "id": ticket["id"]},
    ).fetchone()
    _reset_room(connection, ticket, None)
    changes = {"status": [ticket["status"], "closed"]}
    _add_entry(
        connection, ticket, "closed", actor=None, time=time, changes=changes, highest=highest
    )


def _rows(
    connection: psycopg.Connection, ticket_id: int, *, with_room: bool
) -> list[tuple[str, int]]:
    """Return the rows to lock for a change.

    Closing and reopening also need the room. It comes first, as in the worker. So the worker cannot
    open another ticket in the meantime, and the two never wait for each other.
    """
    rows = [("tickets", ticket_id)]
    if with_room:
        # A ticket always stays in its room, so this needs no lock.
        room = connection.execute(
            "SELECT room_id FROM tickets WHERE id = %s", [ticket_id]
        ).fetchone()
        if room is not None:
            rows.insert(0, ("rooms", room[0]))
    return rows


def _reset_room(
    connection: psycopg.Connection,
    ticket: dict,
    time: datetime | None,
    *,
    paused_until: datetime | None = None,
) -> None:
    """Note when a person closed or reopened the ticket, or None if the system closed it.

    The room is locked. So the last one who did something counts, also if the clock was wrong.
    """
    reset_at = "%(time)s::timestamptz"
    if paused_until is not None:  # only then, a dry reading changes something
        reset_at = AFTER_OLD_ONES.format(reset_at)
    connection.execute(
        f"UPDATE rooms SET humidity_reset_at = {reset_at}, "  # noqa: S608
        "humidity_paused_until = %(paused_until)s WHERE id = %(room)s",
        {"time": time, "paused_until": paused_until, "room": ticket["room_id"]},
    )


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
    ids: Mapping[str, object] | None = None,
    text: str | None = None,
    highest: float | None = None,
) -> None:
    """Add an entry to the history and to the audit log. Without `time`, it is from now.

    Only the history gets the text, which can be private. Only the audit log gets the `ids` of
    people, because two of them can have the same name, and the `highest` humidity, which the
    closing stores.
    """
    changes = dict(changes or {})
    columns = {"ticket_id": ticket["id"], "time": time or ticket["now"], "kind": kind}
    columns["changes"] = Jsonb(changes)
    if actor is not None:  # the role of the worker may not even name these columns
        columns |= {"actor_id": actor, "text": text}
    connection.execute(
        sql.SQL("INSERT INTO ticket_history ({}) VALUES ({})").format(
            sql.SQL(", ").join(map(sql.Identifier, columns)),
            sql.SQL(", ").join(map(sql.Placeholder, columns)),
        ),
        columns,
    )
    details = {"number": ticket["number"], "room": ticket["room"]}
    if changes:
        details["changes"] = changes | dict(ids or {})
    if highest is not None:
        details["highest_humidity"] = highest
    audit.record(
        connection,
        f"ticket.{_ACTIONS[kind]}",
        actor=actor,
        target=f"ticket:{ticket['id']}",
        details=details,
    )
