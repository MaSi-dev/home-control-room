"""The status of a room, as described in docs/api.md."""

from datetime import datetime, timedelta
from enum import StrEnum

SUSPICIOUS_PERIOD = timedelta(minutes=10)
SILENCE_LIMIT = timedelta(minutes=10)


class RoomStatus(StrEnum):
    SUSPICIOUS = "suspicious"
    NO_DATA = "no_data"
    SILENT = "silent"
    OK = "ok"


def room_status(
    *, latest_at: datetime | None, last_rejected_at: datetime | None, now: datetime
) -> RoomStatus:
    """Return the first status that is true.

    `latest_at` is the time of the latest accepted reading, and `last_rejected_at` comes from
    the table `rooms`.
    """
    if last_rejected_at is not None and now - last_rejected_at < SUSPICIOUS_PERIOD:
        return RoomStatus.SUSPICIOUS
    if latest_at is None:
        return RoomStatus.NO_DATA
    if now - latest_at >= SILENCE_LIMIT:
        return RoomStatus.SILENT
    return RoomStatus.OK
