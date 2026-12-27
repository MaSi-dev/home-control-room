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


@dataclass(frozen=True, slots=True)
class LightReading:
    """What a light reports."""

    room: str
    light: str
    measured_at: datetime
    is_reachable: bool
    is_on: bool | None  # None: unknown, because it is not reachable
    brightness: int | None  # %, only of a light that is on and can be dimmed


Message = Reading | Rejection | HeatingReading | LightReading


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
    # The lights come first, and must work before the next message is stored. So of them, nothing
    # must be remembered.
    lights_are_right: bool = False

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


def parse_light(payload: bytes) -> LightReading:
    document = _document(payload)
    is_reachable = _yes_or_no(document, "reachable")
    is_on = brightness = None
    if is_reachable:
        is_on = _yes_or_no(document, "on")
    elif document.get("on", "missing") is not None:
        raise InvalidMessage("on must be null for a light that is not reachable")
    if document.get("brightness", "missing") is not None:
        brightness = _whole_number(document, "brightness", 1, 100)
        if not is_on:
            raise InvalidMessage("only a light that is on has a brightness")
    return LightReading(
        room=_room(document),
        light=_name(document, "light"),
        measured_at=_time(document),
        is_reachable=is_reachable,
        is_on=is_on,
        brightness=brightness,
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
    return _name(document, "room")


def _name(document: dict, field: str) -> str:
    """Return the name of a room or light. Both follow the same rules."""
    name = document.get(field)
    if not isinstance(name, str) or not name.strip() or not name.isprintable():
        raise InvalidMessage(f"{field} is not a name")
    if len(name) > MAX_ROOM_LENGTH:
        raise InvalidMessage(f"{field} is too long")
    if names_a_device(name):
        raise InvalidMessage(f"{field} contains an address or the name of a sensor")
    return name


def _yes_or_no(document: dict, name: str) -> bool:
    value = document.get(name)
    if not isinstance(value, bool):
        raise InvalidMessage(f"{name} is not true or false")
    return value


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
