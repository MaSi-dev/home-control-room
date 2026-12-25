"""/api/audit-log"""

from typing import Annotated

from fastapi import APIRouter, Query

from home_control_room.server import audit
from home_control_room.server.api.access import Admin, Database
from home_control_room.server.api.models import AuditEntry, AuditPage, Person

router = APIRouter()


@router.get("/audit-log")
def get_audit_log(
    current: Admin,
    pool: Database,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    before: Annotated[str | None, Query(pattern=r"^[0-9]{1,18}$")] = None,
) -> AuditPage:
    with pool.connection() as connection:
        # One more than needed shows whether there is another page.
        rows = audit.entries(
            connection, limit=limit + 1, before=None if before is None else int(before)
        )
    items = [
        AuditEntry(
            id=row["id"],
            time=row["time"],
            actor=None
            if row["actor_id"] is None
            else Person(id=row["actor_id"], display_name=row["display_name"]),
            action=row["action"],
            target=row["target"],
            details=row["details"],
        )
        for row in rows[:limit]
    ]
    return AuditPage(items=items, next=str(items[-1].id) if len(rows) > limit else None)
