"""The data in requests and answers, as in docs/api.md."""

import unicodedata
from datetime import UTC, datetime
from typing import Annotated, Literal, Required, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    StringConstraints,
    WithJsonSchema,
    with_config,
)
from typing_extensions import TypedDict

from home_control_room.server import accounts, passwords, tickets
from home_control_room.server.accounts import is_readable


def _iso(time: datetime) -> str:
    return time.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _readable(text: str) -> str:
    if not is_readable(text):
        raise ValueError
    return text


def _comment(text: str) -> str:
    """Allow lines and tabs, but no other control characters. A database cannot store all."""
    text = text.replace("\r\n", "\n")
    if any(unicodedata.category(char) in ("Cc", "Cs") and char not in "\n\t" for char in text):
        raise ValueError
    return text


def _one_digit(number: float) -> float:
    if round(number, 1) != number:
        raise ValueError
    return number


Time = Annotated[
    datetime,
    PlainSerializer(_iso, return_type=str),
    WithJsonSchema({"type": "string", "format": "date-time"}),
]
Role = Literal["resident", "admin"]
ErrorCode = Literal[
    "bad_request",
    "not_logged_in",
    "wrong_login",
    "forbidden",
    "csrf",
    "password_change_required",
    "not_found",
    "username_taken",
    "last_admin",
    "conflict",
    "room_has_open_ticket",
    "invalid",
    "too_many_attempts",
    "unavailable",
]

# What someone types into a login form. The rules for new passwords do not matter here.
AnyText = Annotated[str, StringConstraints(max_length=1000)]
NewPassword = Annotated[
    str, StringConstraints(min_length=passwords.MIN_LENGTH, max_length=passwords.MAX_LENGTH)
]
Username = Annotated[
    str,
    StringConstraints(
        min_length=accounts.MIN_USERNAME,
        max_length=accounts.MAX_USERNAME,
        pattern=r"^[A-Za-z0-9._-]+$",
    ),
    AfterValidator(str.lower),
]
DisplayName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=accounts.MAX_DISPLAY_NAME),
    AfterValidator(_readable),
]

Comment = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=tickets.MAX_COMMENT),
    AfterValidator(_comment),
]
Limit = Annotated[float, Field(ge=30, le=95, allow_inf_nan=False), AfterValidator(_one_digit)]

# No conversion, for example from "true" to true, and no unknown fields.
REQUEST = ConfigDict(strict=True, extra="forbid")


class Error(BaseModel):
    code: ErrorCode
    message: str
    fields: dict[str, Literal["required", "too_short", "too_long", "invalid"]] | None = None


class ErrorBody(BaseModel):
    error: Error


# Session and own account


class LoginRequest(BaseModel):
    model_config = REQUEST
    username: AnyText
    password: AnyText


class PasswordChangeRequest(BaseModel):
    model_config = REQUEST
    current_password: AnyText
    new_password: NewPassword


class SessionUser(BaseModel):
    id: int
    username: str
    display_name: str
    role: Role
    must_change_password: bool


class Session(BaseModel):
    user: SessionUser
    csrf_token: str


# Rooms and readings


class Reading(BaseModel):
    measured_at: Time
    temperature: float
    humidity: float
    battery: int
    rssi: int


class Climate(BaseModel):
    dew_point: float | None
    absolute_humidity: float | None
    known_hours: int | None
    damp_hours: int | None
    surface_humidity: int | None
    mould_risk: Literal["low", "medium", "high"] | None


# What the thermostats report. It is separate from the humidity sensor of the room.
class Heating(BaseModel):
    measured_at: Time
    temperature: float
    target_temperature: float | None
    valve_position: int | None
    status: Literal["ok", "silent"]


# What a light reports. `on` is null for a light that is not reachable.
class Light(BaseModel):
    name: str
    measured_at: Time
    reachable: bool
    on: bool | None
    brightness: int | None
    status: Literal["ok", "silent"]


class HumidityLimits(BaseModel):
    open_above: float
    close_below: float
    minutes: int


class HumidityLimitsRequest(BaseModel):
    model_config = REQUEST
    open_above: Limit
    close_below: Limit
    minutes: Annotated[int, Field(ge=5, le=240)]


class OpenTicket(BaseModel):
    id: int
    number: str


class Room(BaseModel):
    id: int
    name: str
    status: Literal["ok", "silent", "suspicious", "no_data"]
    had_sensor: bool
    latest: Reading | None
    climate: Climate
    heating: Heating | None
    lights: list[Light]
    limits: HumidityLimits
    open_ticket: OpenTicket | None


class RoomList(BaseModel):
    items: list[Room]
    server_time: Time


HistoryRange = Literal["24h", "7d", "30d"]


class HistoryPoint(BaseModel):
    time: Time
    temperature: float
    temperature_min: float
    temperature_max: float
    humidity: float
    humidity_min: float
    humidity_max: float


class History(BaseModel):
    range: HistoryRange
    from_: Annotated[Time, Field(serialization_alias="from")]
    to: Time
    step_seconds: int
    points: list[HistoryPoint]


# Users


class User(BaseModel):
    id: int
    username: str
    display_name: str
    role: Role
    active: bool
    must_change_password: bool
    created_at: Time
    last_login_at: Time | None

    @classmethod
    def of(cls, user: accounts.User) -> Self:
        return cls.model_validate(user, from_attributes=True)


class UserList(BaseModel):
    items: list[User]


class UserCreateRequest(BaseModel):
    model_config = REQUEST
    username: Username
    display_name: DisplayName
    role: Role
    password: NewPassword


@with_config(REQUEST)
class UserChangeRequest(TypedDict, total=False):
    display_name: DisplayName
    role: Role
    active: bool


class PasswordResetRequest(BaseModel):
    model_config = REQUEST
    password: NewPassword


class Person(BaseModel):
    id: int
    display_name: str


class PersonList(BaseModel):
    items: list[Person]


# Tickets

TicketState = Literal["open", "closed", "all"]
TicketStatus = Literal["new", "in_progress", "on_hold", "closed"]
Priority = Literal["critical", "high", "medium", "low"]


class TicketRoom(BaseModel):
    id: int
    name: str


class TicketDetails(HumidityLimits):
    highest_humidity: float


class Ticket(BaseModel):
    id: int
    number: str
    kind: Literal["humidity"]
    room: TicketRoom
    status: TicketStatus
    priority: Priority
    assignee: Person | None
    opened_at: Time
    due_at: Time
    overdue: bool
    reopened_at: Time | None
    closed_at: Time | None
    version: int
    details: TicketDetails


class TicketEntry(BaseModel):
    id: int
    time: Time
    actor: Person | None
    kind: Literal["opened", "changed", "comment", "closed", "reopened"]
    changes: dict[str, list[str | None]]
    text: str | None


class TicketWithHistory(Ticket):
    history: list[TicketEntry]


class TicketPage(BaseModel):
    items: list[Ticket]
    next: str | None


@with_config(REQUEST)
class TicketChangeRequest(TypedDict, total=False):
    version: Required[int]
    status: TicketStatus
    priority: Priority
    assignee_id: int | None


class CommentRequest(BaseModel):
    model_config = REQUEST
    text: Comment


class ReopenRequest(BaseModel):
    model_config = REQUEST
    version: int
    reason: Comment


# Audit log


class AuditEntry(BaseModel):
    id: int
    time: Time
    actor: Person | None
    action: str
    target: str | None
    details: dict[str, object]


class AuditPage(BaseModel):
    items: list[AuditEntry]
    next: str | None


class Health(BaseModel):
    status: Literal["ok"]
