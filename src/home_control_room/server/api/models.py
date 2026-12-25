"""The data in requests and answers, as in docs/api.md."""

from datetime import UTC, datetime
from typing import Annotated, Literal, Self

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

from home_control_room.server import accounts, passwords
from home_control_room.server.accounts import is_readable


def _iso(time: datetime) -> str:
    return time.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _readable(text: str) -> str:
    if not is_readable(text):
        raise ValueError
    return text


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


class HumidityLimits(BaseModel):
    open_above: float
    close_below: float
    minutes: int


class OpenTicket(BaseModel):
    id: int
    number: str


class Room(BaseModel):
    id: int
    name: str
    status: Literal["ok", "silent", "suspicious", "no_data"]
    latest: Reading | None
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
