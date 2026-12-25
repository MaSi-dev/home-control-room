"""/api/rooms"""

from fastapi import APIRouter

from home_control_room.server import rooms
from home_control_room.server.api.access import Database, Resident
from home_control_room.server.api.models import (
    History,
    HistoryPoint,
    HistoryRange,
    HumidityLimits,
    Reading,
    Room,
    RoomList,
)
from home_control_room.server.errors import Refused
from home_control_room.server.room_status import room_status

# The same for all rooms until part 5.
DEFAULT_LIMITS = HumidityLimits(open_above=65, close_below=60, minutes=30)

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
        limits=DEFAULT_LIMITS,
        open_ticket=None,
    )


@router.get("/rooms/{room_id}/history")
def get_history(room_id: int, range: HistoryRange, current: Resident, pool: Database) -> History:
    chosen = rooms.RANGES[range]
    with pool.connection() as connection:
        if not rooms.exists(connection, room_id):
            raise Refused("not_found", "There is no such room.")
        start, end = rooms.period(chosen, rooms.database_time(connection))
        points = rooms.history(connection, room_id, chosen.step, start, end)
    return History(
        range=range,
        from_=start,
        to=end,
        step_seconds=int(chosen.step.total_seconds()),
        points=[HistoryPoint.model_validate(point) for point in points],
    )
