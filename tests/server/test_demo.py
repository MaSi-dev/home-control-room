import itertools
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from home_control_room.collectors.govee.simulator import simulated_sensors
from home_control_room.server import accounts, demo
from home_control_room.server.humidity import Limits, evaluate

NOW = datetime(2030, 6, 15, 12, 0, 30, tzinfo=UTC)
LOGINS = {"alex": "invented hash", "sam": "invented hash"}


@pytest.fixture(scope="module")
def rooms():
    return {
        sensor.room: (sensor, list(demo.history(sensor, NOW))) for sensor in simulated_sensors()
    }


def test_the_same_time_gives_the_same_history(rooms):
    for sensor, rows in rooms.values():
        assert list(demo.history(sensor, NOW)) == rows


def test_history_is_30_days_with_gaps_and_showers(rooms):
    for room, (_, rows) in rooms.items():
        times = [row[0] for row in rows]
        assert times[0] == NOW.replace(second=0) - timedelta(days=30)
        assert times[-1] == NOW.replace(second=0) - timedelta(minutes=1)
        steps = [second - first for first, second in itertools.pairwise(times)]
        gaps = [step for step in steps if step != timedelta(minutes=1)]
        assert len(gaps) == len(demo.GAPS[room])
        assert min(gaps) >= timedelta(minutes=30)
    humid = {room: max(row[2] for row in rows) for room, (_, rows) in rooms.items()}
    assert humid["bathroom"] > 75
    assert max(humid["bedroom"], humid["living_room"]) < 65


def test_live_readings_continue_without_a_jump(rooms):
    for sensor, rows in rooms.values():
        for row in rows[-10:]:
            assert abs(row[1] - sensor.typical_temperature) < 1
            assert abs(row[2] - sensor.typical_humidity) < 2.5
        # And nothing jumps in the history itself, except after a gap.
        for (time, *before), (later, *after) in itertools.pairwise(rows):
            if later - time == timedelta(minutes=1):
                assert abs(after[0] - before[0]) < 0.6
                assert abs(after[1] - before[1]) < 9


@pytest.mark.parametrize("hours", range(0, 24, 3))
def test_there_is_always_an_open_ticket_in_the_bathroom(hours):
    now = NOW + timedelta(days=hours, hours=hours)
    for sensor in simulated_sensors():
        rows = [(row[0], Decimal(str(row[2]))) for row in demo.history(sensor, now)]
        episodes = evaluate(rows, Limits(Decimal(65), Decimal(60), 30), is_open=False)
        if sensor.room != "bathroom":
            assert episodes == []
            continue
        assert len(episodes) > 5
        assert [one.closed_at is None for one in episodes] == [False] * (len(episodes) - 1) + [True]
        assert episodes[-1].opened_at > now - timedelta(hours=1)
        # The live readings start here. They neither close the ticket nor open another one.
        assert 60 < sensor.typical_humidity < 65


def test_the_command_fills_the_database_and_checks_it(app, owner, monkeypatch, tmp_path):
    for name in ("ADMIN", "RESIDENT"):
        (tmp_path / name).write_text("invented demo word", encoding="utf-8")
        monkeypatch.setenv(f"HCR_DEMO_{name}_PASSWORD_FILE", str(tmp_path / name))
    monkeypatch.setenv("HCR_DEMO", "yes")
    options = {"conninfo": app.info.dsn, "password": app.info.password, "autocommit": True}
    monkeypatch.setattr(demo, "connection_options", lambda _: options)
    tickets = "SELECT status, count(*) FROM tickets GROUP BY status ORDER BY status DESC"
    for _ in range(2):  # the second time changes nothing
        assert demo.main() == 0
        (new, closed) = owner.execute(tickets).fetchall()
        assert new == ("new", 1)
        assert closed[1] > 5
        entries = "SELECT count(*) FROM audit_log WHERE action LIKE 'ticket.%'"
        assert owner.execute(entries).fetchone() == (2 * closed[1] + 1,)
    assert owner.execute(
        "SELECT rooms.name FROM tickets JOIN rooms ON rooms.id = room_id WHERE status = 'new'"
    ).fetchone() == ("bathroom",)


def test_fill_an_empty_database_once(app, owner):
    assert demo.fill(app, LOGINS, now=NOW) is True
    users = [
        (user.username, user.role, user.must_change_password) for user in accounts.all_users(app)
    ]
    assert users == [("alex", "admin", False), ("sam", "resident", False)]
    before = owner.execute("SELECT count(*), min(measured_at) FROM readings").fetchone()
    assert before[0] > 120_000
    assert demo.fill(app, LOGINS, now=NOW + timedelta(days=1)) is False
    assert owner.execute("SELECT count(*), min(measured_at) FROM readings").fetchone() == before


@pytest.mark.parametrize("table", ["rooms", "users"])
def test_a_real_database_is_never_touched(app, owner, add_user, table):
    if table == "users":
        add_user("robin")
    else:
        owner.execute("INSERT INTO rooms (name) VALUES ('bathroom')")
    with pytest.raises(demo.NotADemo):
        demo.fill(app, LOGINS, now=NOW)
    counts = "SELECT (SELECT count(*) FROM rooms) + (SELECT count(*) FROM users)"
    assert owner.execute(counts).fetchone() == (1,)


def test_the_command_needs_the_setting_of_the_demo(monkeypatch, caplog):
    for value in (None, "", "no", "1"):
        if value is None:
            monkeypatch.delenv("HCR_DEMO", raising=False)
        else:
            monkeypatch.setenv("HCR_DEMO", value)
        assert demo.main() == 2
    assert "only in the demo" in caplog.text
