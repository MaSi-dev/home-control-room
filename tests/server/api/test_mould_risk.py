"""The estimate in GET /api/rooms. The calculation itself is tested in test_climate.py."""

import pytest

from home_control_room.server import humidity_check


def add_day(owner, room, temperature, humidity, *, hours=24, until=0):
    """One reading per minute for `hours`, until so many hours ago."""
    owner.execute("INSERT INTO rooms (name) VALUES (%s) ON CONFLICT DO NOTHING", [room])
    owner.execute(
        "INSERT INTO readings SELECT id, now() - n * interval '1 minute', %s, %s, 87, -66 "
        "FROM rooms, generate_series(%s::int, %s::int) AS n WHERE name = %s",
        [temperature, humidity, until * 60, (until + hours) * 60 - 1, room],
    )


def climate_of(browser, room="bathroom"):
    items = browser.get("/api/rooms").json()["items"]
    return next(item["climate"] for item in items if item["name"] == room)


def estimate(browser, room="bathroom"):
    climate = climate_of(browser, room)
    return climate["surface_humidity"], climate["mould_risk"]


def test_each_room_has_its_own_risk(resident, owner):
    add_day(owner, "living_room", 20, 45)
    add_day(owner, "bedroom", 20, 55)
    add_day(owner, "bathroom", 20, 65)
    assert estimate(resident, "living_room") == (60, "low")
    assert estimate(resident, "bedroom") == (73, "medium")
    # The mock of the web app must have the same values, see web/tests/unit/mock.test.ts.
    assert climate_of(resident, "living_room")["dew_point"] == 7.7
    assert climate_of(resident, "bedroom")["dew_point"] == 10.7
    assert climate_of(resident) == {
        "dew_point": 13.2,
        "absolute_humidity": 11.2,
        "known_hours": 24,
        "damp_hours": 24,
        "surface_humidity": 86,
        "mould_risk": "high",
    }


def test_the_average_of_the_day_counts_and_not_the_latest_reading(resident, owner):
    add_day(owner, "bathroom", 20, 45, hours=23, until=1)
    add_day(owner, "bathroom", 20, 90, hours=1)
    assert estimate(resident)[1] == "low"
    # The dew point is that of the latest one.
    assert climate_of(resident)["dew_point"] == 18.3


def test_a_day_with_many_damp_hours_is_no_low_risk(resident, owner):
    """The average alone would say 67 %, low."""
    add_day(owner, "bathroom", 20, 36, hours=11)
    add_day(owner, "bathroom", 20, 63, hours=13, until=11)
    assert estimate(resident) == (67, "high")
    assert climate_of(resident)["damp_hours"] == 13


def test_says_how_many_hours_are_known(resident, owner):
    add_day(owner, "bathroom", 20, 40, hours=9)
    add_day(owner, "bathroom", 20, 63, hours=5, until=12)
    climate = climate_of(resident)
    assert (climate["known_hours"], climate["damp_hours"]) == (14, 5)


def test_warm_and_cold_hours_are_not_mixed(resident, owner):
    add_day(owner, "bathroom", 16, 64, hours=12)
    add_day(owner, "bathroom", 24, 55, hours=12, until=12)
    assert estimate(resident) == (79, "medium")  # 80 % would be more than in any hour


def test_older_readings_do_not_count(resident, owner):
    add_day(owner, "bathroom", 20, 45)
    add_day(owner, "bathroom", 20, 99, hours=48, until=24)
    assert estimate(resident) == (60, "low")


def test_it_needs_readings_from_12_hours(resident, owner):
    add_day(owner, "bathroom", 20, 65, hours=10)
    assert estimate(resident) == (None, None)
    assert climate_of(resident)["known_hours"] == 10
    # Many readings do not replace hours.
    owner.execute(
        "INSERT INTO readings SELECT 1, now() - n * interval '7 seconds', 20, 65, 87, -66 "
        "FROM generate_series(1, 4000) AS n ON CONFLICT DO NOTHING"
    )
    assert estimate(resident) == (None, None)
    add_day(owner, "bathroom", 20, 65, hours=2, until=20)
    assert estimate(resident) == (86, "high")


def test_each_hour_counts_the_same(resident, owner):
    """Otherwise a time with a bad reception would nearly disappear."""
    add_day(owner, "bathroom", 20, 40, hours=12)
    owner.execute(
        "INSERT INTO readings SELECT 1, now() - n * interval '20 minutes', 20, 80, 87, -66 "
        "FROM generate_series(36, 71) AS n"
    )
    # As with about 60 %. If every reading counted the same, it would be 41 %.
    assert 77 <= estimate(resident)[0] <= 82


@pytest.mark.parametrize("status", ["silent", "suspicious"])
def test_no_risk_that_looks_fresh_without_trustworthy_readings(resident, owner, status):
    add_day(owner, "bathroom", 20, 65)
    if status == "silent":
        owner.execute("DELETE FROM readings WHERE measured_at > now() - interval '11 minutes'")
    else:
        owner.execute("UPDATE rooms SET last_rejected_at = now()")
    (room,) = resident.get("/api/rooms").json()["items"]
    assert room["status"] == status
    # The values of the latest reading stay, like the reading itself.
    assert room["climate"] == {
        "dew_point": 13.2,
        "absolute_humidity": 11.2,
        "known_hours": None,
        "damp_hours": None,
        "surface_humidity": None,
        "mould_risk": None,
    }


def test_readings_from_a_wrong_clock_never_count(resident, owner):
    add_day(owner, "bathroom", 20, 45)
    before = climate_of(resident)
    owner.execute(  # marked, between the others
        "INSERT INTO readings SELECT 1, now() - n * interval '31 seconds', 20, 99, 87, -66, true "
        "FROM generate_series(1, 2700) AS n ON CONFLICT DO NOTHING"
    )
    owner.execute(  # not marked yet, but in the future
        "INSERT INTO readings SELECT 1, now() + n * interval '1 minute', 20, 99, 87, -66 "
        "FROM generate_series(6, 2000) AS n"
    )
    assert climate_of(resident) == before


def add_ahead(owner, minutes, humidity=99):
    """So little ahead that the reading itself is shown."""
    owner.execute(
        "INSERT INTO readings SELECT id, now() + %s * interval '1 minute', 20, %s, 87, -66 "
        "FROM rooms",
        [minutes, humidity],
    )


@pytest.mark.parametrize("minutes", [1, 4])
def test_a_reading_from_the_next_minutes_does_not_change_the_estimate(resident, owner, minutes):
    add_day(owner, "bathroom", 20, 51, hours=12)
    before = climate_of(resident)
    assert (before["surface_humidity"], before["mould_risk"]) == (68, "low")
    add_ahead(owner, minutes)
    (room,) = resident.get("/api/rooms").json()["items"]
    assert room["latest"]["humidity"] == 99
    # The dew point and the water in the air belong to the reading that is shown.
    of_latest = {"dew_point": 19.8, "absolute_humidity": 17.1}
    assert room["climate"] == before | of_latest


@pytest.mark.parametrize("minutes", [1, 4])
def test_a_reading_from_the_next_minutes_is_no_hour(resident, owner, minutes):
    add_day(owner, "bathroom", 20, 65, hours=11)
    add_ahead(owner, minutes)
    assert climate_of(resident)["known_hours"] == 11
    assert estimate(resident) == (None, None)


@pytest.mark.parametrize("minutes", [1, 4])
def test_a_reading_from_the_next_minutes_does_not_make_old_ones_current(resident, owner, minutes):
    add_day(owner, "bathroom", 20, 65)
    owner.execute("DELETE FROM readings WHERE measured_at > now() - interval '11 minutes'")
    add_ahead(owner, minutes)
    climate = climate_of(resident)
    assert (climate["known_hours"], climate["mould_risk"]) == (None, None)


def test_a_reading_without_water_has_no_dew_point(resident, owner):
    add_day(owner, "bathroom", 20, 0, hours=1)
    climate = climate_of(resident)
    assert (climate["dew_point"], climate["absolute_humidity"]) == (None, 0)


def test_new_limits_return_the_room_with_its_climate(admin, owner):
    add_day(owner, "bathroom", 20, 65)
    before = climate_of(admin)
    limits = {"open_above": 70, "close_below": 60, "minutes": 30}
    assert admin.put("/api/rooms/1/limits", limits).json()["climate"] == before


def test_a_high_risk_opens_no_ticket_and_writes_nothing(resident, owner, worker_db):
    """The Product Owner does not want tickets from this value yet."""
    add_day(owner, "bathroom", 22, 64)  # below the limit for tickets
    owner.execute("UPDATE rooms SET humidity_checked_until = now() - interval '2 days'")
    entries = "SELECT count(*) FROM audit_log"
    before = owner.execute(entries).fetchone()
    for _ in range(3):
        assert estimate(resident)[1] == "high"
        humidity_check.check_all(worker_db)
    assert owner.execute("SELECT count(*) FROM tickets").fetchone() == (0,)
    assert owner.execute("SELECT count(*) FROM ticket_history").fetchone() == (0,)
    assert owner.execute(entries).fetchone() == before
