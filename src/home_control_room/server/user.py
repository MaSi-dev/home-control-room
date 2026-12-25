"""One user, as it is in the database. The modules for users and for sessions both need it."""

from dataclasses import dataclass, field
from datetime import datetime

USER_COLUMNS = (
    "id, username, display_name, role, active, must_change_password, created_at, last_login_at, "
    "password_hash, password_changed_at"
)


@dataclass(frozen=True, slots=True)
class User:
    id: int
    username: str
    display_name: str
    role: str
    active: bool
    must_change_password: bool
    created_at: datetime
    last_login_at: datetime | None
    password_hash: str = field(repr=False)
    password_changed_at: datetime

    @property
    def target(self) -> str:
        """The name of this user in the audit log."""
        return f"user:{self.id}"
