"""The connections of all programs."""

from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from psycopg import sql

from home_control_room.server import humidity_check, tickets
from home_control_room.server.database import connection_options


@pytest.fixture
def berlin(worker_db, owner, tmp_path):
    """A connection as in the worker. The server has a time zone with summer time."""
    file = tmp_path / "password"
    file.write_text(worker_db.info.password, encoding="utf-8")
    database = sql.Identifier(worker_db.info.dbname)
    owner.execute(sql.SQL("ALTER DATABASE {} SET timezone = 'Europe/Berlin'").format(database))
    parameters = {**worker_db.info.get_parameters(), "options": ""}
    options = connection_options({"HCR_DB_PASSWORD_FILE": str(file)}, statement_timeout=7)
    with psycopg.connect(**{**parameters, **options}) as connection:
        yield connection


def test_the_time_zone_is_always_utc(berlin):
    settings = [berlin.execute(f"SHOW {name}").fetchone()[0] for name in ("timezone",
        "search_path", "statement_timeout")]  # fmt: skip
    assert settings == ["UTC", "hcr", "7s"]


# In these nights, summer time begins and ends at 1:00 UTC.
@pytest.mark.parametrize("night", [datetime(2030, 3, 31, tzinfo=UTC),
                                   datetime(2030, 10, 27, tzinfo=UTC)])  # fmt: skip
def test_the_change_of_summer_time_does_not_matter(berlin, owner, monkeypatch, night):
    start = night + timedelta(minutes=45)
    now = start + timedelta(minutes=30)
    monkeypatch.setattr(humidity_check, "_NOW", f"SELECT '{now.isoformat()}'::timestamptz")
    owner.execute(
        "INSERT INTO rooms (name, humidity_checked_until) VALUES ('bathroom', '2030-01-01Z')"
    )
    owner.execute(
        "INSERT INTO readings SELECT 1, %s + n * interval '1 minute', 20, 70, 87, -66 "
        "FROM generate_series(0, 30) AS n",
        [start],
    )
    humidity_check.check_all(berlin)
    ticket = tickets.get(berlin, 1)
    assert ticket["opened_at"] == now
    # In UTC, because Python ignores such a change between two times of the same zone.
    assert tickets.due_at(ticket).astimezone(UTC) - now == timedelta(hours=24)
