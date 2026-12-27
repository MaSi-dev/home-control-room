"""/api/rooms"""

from datetime import datetime
from decimal import Decimal

from fastapi import APIRouter

from home_control_room.server import climate, readings, rooms, tickets
from home_control_room.server.api.access import Admin, Database, Resident
from home_control_room.server.api.models import (
    Climate,
    Heating,
    History,
    HistoryPoint,
    HistoryRange,
    HumidityLimits,
    HumidityLimitsRequest,
    Light,
    OpenTicket,
    Reading,
    Room,
    RoomList,
)
from home_control_room.server.errors import Refused
from home_control_room.server.humidity import Limits
from home_control_room.server.room_status import SILENCE_LIMIT, RoomStatus, room_status

router = APIRouter()


@router.get("/rooms")
def get_rooms(current: Resident, pool: Database) -> RoomList:
    with pool.connection() as connection:
        rows = list(rooms.latest(connection))
        now = rows[0]["server_time"] if rows else rooms.database_time(connection)
    return RoomList(items=[_room(row) for row in rows], server_time=now)


def _room(row: dict) -> Room:
    status = room_status(
        latest_at=row["measured_at"],
        last_rejected_at=row["last_rejected_at"],
        now=row["server_time"],
    )
    return Room(
        id=row["id"],
        name=row["name"],
        status=status,
        had_sensor=row["had_sensor"],
        latest=None if row["measured_at"] is None else Reading.model_validate(row),
        climate=_climate(row),
        heating=_heating(row),
        lights=[_light(light, row["server_time"]) for light in row["lights"]],
        limits=HumidityLimits.model_validate(row),
        open_ticket=None
        if row["ticket_id"] is None
        else OpenTicket(id=row["ticket_id"], number=row["ticket_number"]),
    )


def _heating(row: dict) -> Heating | None:
    if row["heating_at"] is None:
        return None
    return Heating(
        measured_at=row["heating_at"],
        temperature=row["heating_temperature"],
        target_temperature=row["target_temperature"],
        valve_position=row["valve_position"],
        status=_silent_or_ok(row["heating_at"], row["server_time"]),
    )


def _light(light: dict, now: datetime) -> Light:
    # The database puts all lights of a room into one JSON value, which has no type for times.
    measured_at = datetime.fromisoformat(light["measured_at"])
    return Light.model_validate(
        {**light, "measured_at": measured_at, "status": _silent_or_ok(measured_at, now)}
    )


def _silent_or_ok(measured_at: datetime, now: datetime) -> str:
    return "silent" if now - measured_at >= SILENCE_LIMIT else "ok"


def _climate(row: dict) -> Climate:
    dew_point = absolute = known_hours = estimate = None
    if row["measured_at"] is not None:
        latest = row["temperature"], row["humidity"]
        dew_point, absolute = climate.dew_point(*latest), climate.absolute_humidity(*latest)
    # Without current and trustworthy readings, a risk would look as if it were from now. This can
    # differ from the status of the room, because `latest` can be from the next minutes.
    status = room_status(
        latest_at=row["newest_of_day"],
        last_rejected_at=row["last_rejected_at"],
        now=row["server_time"],
    )
    if status == RoomStatus.OK:
        hours = list(zip(row["hourly_temperature"], row["hourly_humidity"], strict=True))
        known_hours, estimate = len(hours), climate.estimate(hours)
    return Climate(
        dew_point=None if dew_point is None else round(dew_point, 1),
        absolute_humidity=None if absolute is None else round(absolute, 1),
        known_hours=known_hours,
        damp_hours=None if estimate is None else estimate.damp_hours,
        surface_humidity=None if estimate is None else estimate.surface_humidity,
        mould_risk=None if estimate is None else estimate.mould_risk,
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
