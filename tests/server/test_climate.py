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
    assert climate.surface_humidity(20, 0) == 0


@pytest.mark.parametrize("temperature", [-100, 100])
@pytest.mark.parametrize("humidity", [0, 0.1, 100])
def test_all_values_that_the_server_accepts(temperature, humidity):
    climate.dew_point(temperature, humidity)
    assert climate.absolute_humidity(temperature, humidity) >= 0
    assert 0 <= climate.surface_humidity(temperature, humidity) <= 100


# This is the table in docs/decisions/0011-mould-risk.md.
@pytest.mark.parametrize(
    ("temperature", "medium_from", "high_from"),
    [(5, 70, 80), (10, 63, 72), (14, 59, 67), (16, 57, 65), (18, 55, 62), (20, 53, 60),
     (22, 51, 58), (24, 49, 57), (26, 48, 55)],
)  # fmt: skip
def test_the_risk_depends_on_the_temperature_of_the_room(temperature, medium_from, high_from):
    def risk(humidity):
        return climate.estimate([(temperature, humidity)] * 24).mould_risk

    first = {}
    for humidity in range(101):
        first.setdefault(risk(humidity), humidity)
    assert first == {"low": 0, "medium": medium_from, "high": high_from}


@pytest.mark.parametrize(
    ("average", "damp_hours", "risk"),
    [
        (0, 0, "low"),
        (69, 5, "low"),
        (70, 0, "medium"),
        (69, 6, "medium"),
        (79, 11, "medium"),
        (80, 0, "high"),
        (0, 12, "high"),
        (100, 24, "high"),
    ],
)
def test_limits_of_the_risk(average, damp_hours, risk):
    assert climate.mould_risk(average, damp_hours) == risk


def test_a_spot_is_never_warmer_than_the_room():
    for temperature in (4.9, 0, -10):
        assert climate.surface_humidity(temperature, 75) == pytest.approx(75)


def test_water_on_the_wall_is_100_percent():
    assert climate.surface_humidity(22, 95) == 100


def test_less_than_half_a_day_is_not_enough():
    assert climate.estimate([]) is None
    assert climate.estimate([(20, 90)] * 11) is None
    assert climate.estimate([(20, 50)] * 12) == climate.Estimate(66, 0, "low")


def test_long_damp_times_do_not_disappear_in_the_average():
    """At 20 °C, 63 % in the room are 84 % at the spot, and 36 % are 48 %."""

    def day(damp_hours):
        return climate.estimate([(20, 63)] * damp_hours + [(20, 36)] * (24 - damp_hours))

    assert day(13) == climate.Estimate(67, 13, "high")
    assert [day(hours).mould_risk for hours in (5, 6, 11, 12)] == [
        "low",
        "medium",
        "medium",
        "high",
    ]


def test_missing_hours_do_not_make_the_damp_ones_fewer():
    # 6 of only 12 known hours are as many as 6 of 24.
    assert climate.estimate([(20, 63)] * 6 + [(20, 20)] * 6) == climate.Estimate(55, 6, "medium")


def test_the_average_is_never_higher_than_the_dampest_hour():
    hours = [(16, 64)] * 12 + [(24, 55)] * 12
    surfaces = [climate.surface_humidity(*hour) for hour in hours]
    assert max(surfaces) == pytest.approx(79.22, abs=0.005)
    assert fmean(surfaces) == pytest.approx(78.63, abs=0.005)
    assert climate.estimate(hours) == climate.Estimate(79, 0, "medium")


def test_an_hour_with_water_on_the_wall_counts_as_100_percent():
    """Without this limit for each hour, 12 very damp ones could lift the average too much."""
    dry = climate.surface_humidity(20, 30)
    expected = round((12 * 100 + 12 * dry) / 24)
    assert climate.estimate([(20, 99)] * 12 + [(20, 30)] * 12).surface_humidity == expected


def test_the_hours_fit_to_the_average():
    """Both are rounded, so "80 % on average" never comes with 0 hours of 80 %."""
    humidity = 60
    assert 79.5 < climate.surface_humidity(20, humidity) < 80
    assert climate.estimate([(20, humidity)] * 24) == climate.Estimate(80, 24, "high")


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
            climate.surface_humidity(fmean(t for t, _ in hour), fmean(h for _, h in hour))
            for hour in hours.values()
        )
        exact = fmean(
            fmean(climate.surface_humidity(t, h) for t, h in hour) for hour in hours.values()
        )
        assert by_hour == pytest.approx(exact, abs=1)
