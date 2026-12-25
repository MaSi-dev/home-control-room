"""/api/tickets"""

from typing import Annotated

import psycopg
from fastapi import APIRouter, Query

from home_control_room.server import tickets
from home_control_room.server.api.access import Database, Resident
from home_control_room.server.api.models import (
    CommentRequest,
    Person,
    Ticket,
    TicketChangeRequest,
    TicketDetails,
    TicketEntry,
    TicketPage,
    TicketRoom,
    TicketState,
    TicketWithHistory,
)

router = APIRouter()


@router.get("/tickets")
def get_tickets(
    current: Resident,
    pool: Database,
    state: TicketState = "open",
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    before: Annotated[str | None, Query(pattern=r"^[0-9]{1,18}$")] = None,
) -> TicketPage:
    with pool.connection() as connection:
        # One more than needed shows whether there is another page.
        rows = tickets.page(
            connection, state, limit=limit + 1, before=None if before is None else int(before)
        )
    items = [Ticket(**_ticket(row)) for row in rows[:limit]]
    return TicketPage(items=items, next=str(items[-1].id) if len(rows) > limit else None)


@router.get("/tickets/{ticket_id}")
def get_ticket(ticket_id: int, current: Resident, pool: Database) -> TicketWithHistory:
    with pool.connection() as connection:
        return _with_history(connection, tickets.get(connection, ticket_id))


@router.patch("/tickets/{ticket_id}")
def change_ticket(
    ticket_id: int, body: TicketChangeRequest, current: Resident, pool: Database
) -> TicketWithHistory:
    with pool.connection() as connection:
        ticket = tickets.change(connection, current, ticket_id, body)
        return _with_history(connection, ticket)


@router.post("/tickets/{ticket_id}/comments", status_code=201)
def add_comment(
    ticket_id: int, body: CommentRequest, current: Resident, pool: Database
) -> TicketWithHistory:
    with pool.connection() as connection:
        ticket = tickets.comment(connection, current, ticket_id, body.text)
        return _with_history(connection, ticket)


def _ticket(row: dict) -> dict:
    return {
        **row,
        "kind": "humidity",
        "room": TicketRoom(id=row["room_id"], name=row["room"]),
        "assignee": _person(row["assignee_id"], row["assignee"]),
        "due_at": tickets.due_at(row),
        "overdue": tickets.is_overdue(row),
        "details": TicketDetails.model_validate(row),
    }


def _with_history(connection: psycopg.Connection, row: dict) -> TicketWithHistory:
    entries = [
        TicketEntry(**{**entry, "actor": _person(entry["actor_id"], entry["actor"])})
        for entry in tickets.history(connection, row["id"])
    ]
    return TicketWithHistory(**_ticket(row), history=entries)


def _person(user_id: int | None, name: str | None) -> Person | None:
    return None if user_id is None else Person(id=user_id, display_name=name)
