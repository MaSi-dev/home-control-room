import itertools
from datetime import UTC, datetime, timedelta
from statistics import fmean

import pytest

from home_control_room.collectors.govee.simulator import simulated_sensors
from home_control_room.server import climate, demo

MMHG = 1.333224  # hPa


@pytest.mark.parametrize(
    ("temperature", "pressure", "density"),
    [
        (-10, 2.15, 2.36),
        (0, 4.58, 4.85),
        (5, 6.54, 6.8),
        (10, 9.21, 9.4),
        (20, 17.54, 17.3),
        (30, 31.8, 30.4),
        (40, 55.3, 51.1),
    ],
)
def test_saturated_air_is_like_in_a_published_table(temperature, pressure, density):
    """In mmHg and g/m³, from http://hyperphysics.phy-astr.gsu.edu/hbase/Kinetic/watvap.html"""
    assert climate.saturation_pressure(temperature) / MMHG == pytest.approx(pressure, rel=0.004)
    assert climate.absolute_humidity(temperature, 100) == pytest.approx(density, rel=0.005)


def test_examples_of_the_authorities():
    # Bavarian leaflet "Feuchte Wände und Schimmelbildung", page 6
    assert climate.dew_point(20, 50) == pytest.approx(9.3, abs=0.05)
    # "Schimmelleitfaden" of the Umweltbundesamt, info box 4. Its numbers are rounded.
    assert climate.dew_point(22, 50) == pytest.approx(11, abs=0.2)
    assert climate.absolute_humidity(22, 50) == pytest.approx(10, abs=0.4)
    # Vaisala, "Humidity conversion formulas"
    assert climate.absolute_humidity(20, 80) == pytest.approx(13.82, abs=0.05)


def test_the_dew_point_is_where_the_air_is_full():
    for temperature, humidity in itertools.product((-20, -0.1, 0, 21.5, 60), (0.1, 45, 99.9)):
        point = climate.dew_point(temperature, humidity)
        assert point < temperature
        assert climate.saturation_pressure(point) == pytest.approx(
            climate.vapour_pressure(temperature, humidity)
        )
    assert climate.dew_point(21.5, 100) == pytest.approx(21.5)
    assert climate.dew_point(-5, 100) == pytest.approx(-5)  # over liquid water, not ice


def test_air_without_water():
    assert climate.dew_point(20, 0) is None
    assert climate.absolute_humidity(20, 0) == 0
    assert climate.surface_humidity([(20, 0)] * 24) == 0


@pytest.mark.parametrize("temperature", [-100, 100])
@pytest.mark.parametrize("humidity", [0, 0.1, 100])
def test_all_values_that_the_server_accepts(temperature, humidity):
    climate.dew_point(temperature, humidity)
    assert climate.absolute_humidity(temperature, humidity) >= 0
    assert 0 <= climate.surface_humidity([(temperature, humidity)] * 24) <= 100


# This is the table in docs/decisions/0011-mould-risk.md.
@pytest.mark.parametrize(
    ("temperature", "medium_from", "high_from"),
    [(5, 70, 80), (10, 63, 72), (14, 59, 67), (16, 57, 65), (18, 55, 62), (20, 53, 60),
     (22, 51, 58), (24, 49, 57), (26, 48, 55)],
)  # fmt: skip
def test_the_risk_depends_on_the_temperature_of_the_room(temperature, medium_from, high_from):
    def risk(humidity):
        return climate.mould_risk(climate.surface_humidity([(temperature, humidity)] * 24))

    first = {}
    for humidity in range(101):
        first.setdefault(risk(humidity), humidity)
    assert first == {"low": 0, "medium": medium_from, "high": high_from}


@pytest.mark.parametrize(
    ("surface", "risk"),
    [(0, "low"), (69, "low"), (70, "medium"), (79, "medium"), (80, "high"), (100, "high")],
)
def test_limits_of_the_risk(surface, risk):
    assert climate.mould_risk(surface) == risk


def test_a_spot_is_never_warmer_than_the_room():
    for temperature in (4.9, 0, -10):
        assert climate.surface_humidity([(temperature, 75)] * 24) == 75


def test_water_on_the_wall_is_100_percent():
    assert climate.surface_humidity([(22, 95)] * 24) == 100


def test_less_than_half_a_day_is_not_enough():
    assert climate.surface_humidity([]) is None
    assert climate.surface_humidity([(20, 90)] * 11) is None
    assert climate.surface_humidity([(20, 50)] * 12) == 66


def test_every_hour_counts():
    """A shower alone is no risk, but a humid half of the day is."""
    assert climate.surface_humidity([(20, 45)] * 23 + [(20, 90)]) < 70
    assert climate.surface_humidity([(20, 45)] * 12 + [(20, 80)] * 12) >= 80


def test_the_water_is_averaged_and_not_the_relative_humidity():
    # The same amount of water all the time, but the room is cold in the night.
    night = 100 * climate.vapour_pressure(24, 40) / climate.saturation_pressure(12)
    assert night > 80
    mixed = climate.surface_humidity([(24, 40), (12, night)] * 12)
    assert mixed == climate.surface_humidity(
        [(18, 100 * climate.vapour_pressure(24, 40) / climate.saturation_pressure(18))] * 24
    )
    assert mixed < climate.surface_humidity([(18, (40 + night) / 2)] * 24)


def test_averages_of_an_hour_are_as_good_as_every_reading():
    """Also in a bathroom, where showers change both values quickly."""
    now = datetime(2030, 6, 15, 12, 0, 30, tzinfo=UTC)
    (bathroom,) = (sensor for sensor in simulated_sensors() if sensor.has_shower)
    for start in range(1, 6):
        hours = {}
        for time, temperature, humidity, *_ in demo.history(bathroom, now):
            ago = now - timedelta(days=start) - time
            if timedelta(0) <= ago < timedelta(days=1):
                hours.setdefault(ago // timedelta(hours=1), []).append((temperature, humidity))
        by_hour = fmean(
            climate.vapour_pressure(fmean(t for t, _ in hour), fmean(h for _, h in hour))
            for hour in hours.values()
        )
        exact = fmean(
            fmean(climate.vapour_pressure(t, h) for t, h in hour) for hour in hours.values()
        )
        assert by_hour == pytest.approx(exact, rel=0.001)
