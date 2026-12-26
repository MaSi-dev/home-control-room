"""/api/rooms"""

from decimal import Decimal

from fastapi import APIRouter

from home_control_room.server import readings, rooms, tickets
from home_control_room.server.api.access import Admin, Database, Resident
from home_control_room.server.api.models import (
    History,
    HistoryPoint,
    HistoryRange,
    HumidityLimits,
    HumidityLimitsRequest,
    OpenTicket,
    Reading,
    Room,
    RoomList,
)
from home_control_room.server.errors import Refused
from home_control_room.server.humidity import Limits
from home_control_room.server.room_status import room_status

router = APIRouter()


@router.get("/rooms")
def get_rooms(current: Resident, pool: Database) -> RoomList:
    with pool.connection() as connection:
        rows = list(rooms.latest(connection))
        now = rows[0]["server_time"] if rows else rooms.database_time(connection)
    return RoomList(items=[_room(row) for row in rows], server_time=now)


def _room(row: dict) -> Room:
    return Room(
        id=row["id"],
        name=row["name"],
        status=room_status(
            latest_at=row["measured_at"],
            last_rejected_at=row["last_rejected_at"],
            now=row["server_time"],
        ),
        latest=None if row["measured_at"] is None else Reading.model_validate(row),
        limits=HumidityLimits.model_validate(row),
        open_ticket=None
        if row["ticket_id"] is None
        else OpenTicket(id=row["ticket_id"], number=row["ticket_number"]),
    )


@router.put("/rooms/{room_id}/limits")
def set_limits(room_id: int, body: HumidityLimitsRequest, current: Admin, pool: Database) -> Room:
    limits = Limits(Decimal(str(body.open_above)), Decimal(str(body.close_below)), body.minutes)
    with pool.connection() as connection:
        return _room(tickets.set_limits(connection, current, room_id, limits))


@router.get("/rooms/{room_id}/history")
def get_history(room_id: int, range: HistoryRange, current: Resident, pool: Database) -> History:
    chosen = rooms.RANGES[range]
    with pool.connection() as connection:
        if not rooms.exists(connection, room_id):
            raise Refused("not_found", "There is no such room.")
        now = rooms.database_time(connection)
        start, end = rooms.period(chosen, now)
        # The last step is not over yet, but nothing in it can be from the future.
        points = rooms.history(
            connection, room_id, chosen.step, start, min(end, now + readings.MAX_FUTURE)
        )
    return History(
        range=range,
        from_=start,
        to=end,
        step_seconds=int(chosen.step.total_seconds()),
        points=[HistoryPoint.model_validate(point) for point in points],
    )
