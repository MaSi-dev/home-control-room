"""Check the messages of the collectors before they are stored."""

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from home_control_room.mqtt import MAX_ROOM_LENGTH, TARGET_TEMPERATURES, names_a_device

# The clocks of a sensor's collector and the server may differ a little.
MAX_FUTURE = timedelta(minutes=5)

# No clock of this project was ever right outside of this time.
FIRST_TIME = datetime(2020, 1, 1, tzinfo=UTC)
END_OF_TIME = datetime(2100, 1, 1, tzinfo=UTC)


class InvalidMessage(Exception):
    """The message is not valid. The text never quotes the message."""


@dataclass(frozen=True, slots=True)
class Reading:
    room: str
    measured_at: datetime
    temperature: float  # °C
    humidity: float  # %
    battery: int  # %
    rssi: int  # dBm


@dataclass(frozen=True, slots=True)
class Rejection:
    """A collector rejected readings of this room, because they may be false."""

    room: str
    rejected_at: datetime


@dataclass(frozen=True, slots=True)
class HeatingReading:
    """What the thermostats of a room report."""

    room: str
    measured_at: datetime
    temperature: float  # °C
    target_temperature: float | None  # °C
    valve_position: int | None  # %


Message = Reading | Rejection | HeatingReading


@dataclass(slots=True)
class WrongTimes:
    """All that has a later time than `now` was stored with a wrong clock and must be marked.

    `now` is the first moment in which the clock can be trusted. The marking can fail and work
    much later. What was stored since then is right, so it is remembered here.
    """

    now: datetime
    readings: dict[tuple[str, datetime], Reading] = field(default_factory=dict)
    heating: dict[tuple[str, datetime], HeatingReading] = field(default_factory=dict)
    rejections: dict[str, datetime] = field(default_factory=dict)  # the last one of each room

    @property
    def limit(self) -> datetime:
        return self.now + MAX_FUTURE

    def remember(self, message: Message) -> None:
        if isinstance(message, Rejection):
            self.rejections[message.room] = message.rejected_at
        else:
            self._like(message)[message.room, message.measured_at] = message

    def knows_another(self, reading: Reading | HeatingReading) -> bool:
        """Whether a different reading of this room and time was stored since `now`."""
        return self._like(reading).get((reading.room, reading.measured_at), reading) != reading

    def _like(self, reading: Reading | HeatingReading) -> dict:
        return self.heating if isinstance(reading, HeatingReading) else self.readings


def parse(payload: bytes) -> Reading:
    """Return the reading in a message that a collector sent."""
    document = _document(payload)
    return Reading(
        room=_room(document),
        measured_at=_time(document),
        temperature=_number(document, "temperature", -100, 100),
        humidity=_number(document, "humidity", 0, 100),
        battery=_whole_number(document, "battery", 0, 100),
        rssi=_whole_number(document, "rssi", -200, 100),
    )


def parse_rejection(payload: bytes) -> Rejection:
    """Return the content of a message about rejected readings. Its reason is not stored."""
    document = _document(payload)
    return Rejection(room=_room(document), rejected_at=_time(document))


def parse_heating(payload: bytes) -> HeatingReading:
    document = _document(payload)
    target = position = None
    if document.get("target_temperature", "missing") is not None:
        target = _number(document, "target_temperature", *TARGET_TEMPERATURES)
    if document.get("valve_position", "missing") is not None:
        position = _whole_number(document, "valve_position", 0, 100)
    return HeatingReading(
        room=_room(document),
        measured_at=_time(document),
        temperature=_number(document, "temperature", -100, 100),
        target_temperature=target,
        valve_position=position,
    )


def max_future(message: Message) -> timedelta:
    """Return how far the clock of the sender may be ahead of ours.

    Only the collector of the sensors can run on another computer. All others use our clock, so
    what they really measured is never in the future.
    """
    return MAX_FUTURE if isinstance(message, Reading | Rejection) else timedelta(0)


def problem_with_time(message: Message, *, now: datetime, max_age: timedelta) -> str | None:
    """Return why the time of a message does not fit to `now`, or None.

    The message can still be right, because the clock that says `now` can be wrong.
    """
    time = message.rejected_at if isinstance(message, Rejection) else message.measured_at
    if time > now + max_future(message):
        return "its time is in the future"
    if time < now - max_age:
        return "its time is too long ago"
    return None


def _document(payload: bytes) -> dict:
    try:
        document = json.loads(payload)
    except (ValueError, RecursionError):
        raise InvalidMessage("not valid JSON") from None
    if not isinstance(document, dict):
        raise InvalidMessage("not a JSON object")
    return document


def _room(document: dict) -> str:
    room = document.get("room")
    if not isinstance(room, str) or not room.strip() or not room.isprintable():
        raise InvalidMessage("room is not a name")
    if len(room) > MAX_ROOM_LENGTH:
        raise InvalidMessage("room is too long")
    if names_a_device(room):
        raise InvalidMessage("room contains an address or the name of a sensor")
    return room


def _time(document: dict) -> datetime:
    text = document.get("time")
    try:
        time = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        raise InvalidMessage("time is not a date and time") from None
    if time.tzinfo is None:
        raise InvalidMessage("time has no time zone")
    if not FIRST_TIME <= time < END_OF_TIME:
        raise InvalidMessage("time is impossible")
    return time


def _number(document: dict, name: str, lowest: float, highest: float) -> float:
    value = document.get(name)
    # Python counts True and False as numbers, and reads NaN from JSON. Only NaN differs from
    # itself. math.isnan would fail for very large numbers.
    if isinstance(value, bool) or not isinstance(value, int | float) or value != value:
        raise InvalidMessage(f"{name} is not a number")
    if not lowest <= value <= highest:
        raise InvalidMessage(f"{name} is out of range")
    return value


def _whole_number(document: dict, name: str, lowest: int, highest: int) -> int:
    value = _number(document, name, lowest, highest)
    if not isinstance(value, int):
        raise InvalidMessage(f"{name} is not a whole number")
    return value
