import pytest

from home_control_room.collectors.tradfri.lights import LightState, is_light, read_state


def lamp(**values):
    return {"9001": "Hall 1", "9019": 1, "3311": [{"5850": 1, "5851": 152, "9003": 0}]} | values


def test_a_lamp_that_is_on():
    assert read_state(lamp()) == LightState(True, True, 60)


@pytest.mark.parametrize(("value", "percent"), [(1, 1), (2, 1), (127, 50), (253, 100), (254, 100)])
def test_the_brightness_in_percent(value, percent):
    state = read_state(lamp(**{"3311": [{"5850": 1, "5851": value}]}))
    assert state.brightness == percent


@pytest.mark.parametrize("value", [None, 0, -1, 255, True, "152", 1.5, [], 10**400])
def test_a_brightness_that_is_not_known(value):
    assert read_state(lamp(**{"3311": [{"5850": 1, "5851": value}]})) == LightState(
        True, True, None
    )


def test_a_lamp_that_cannot_be_dimmed():
    assert read_state(lamp(**{"3311": [{"5850": 1}]})) == LightState(True, True, None)


def test_a_lamp_that_is_off_has_no_brightness():
    """The gateway keeps the last one for the next time."""
    assert read_state(lamp(**{"3311": [{"5850": 0, "5851": 152}]})) == LightState(True, False, None)


def test_a_lamp_that_cannot_be_reached_says_nothing_about_its_old_state():
    assert read_state(lamp(**{"9019": 0})) == LightState(False, None, None)


@pytest.mark.parametrize(
    "changes",
    [
        {"9019": None},
        {"9019": 2},
        {"9019": "1"},
        {"9019": True},
        {"3311": None},
        {"3311": []},
        {"3311": [5]},
        {"3311": {"5850": 1}},
        {"3311": [{}]},
        {"3311": [{"5850": 2}]},
        {"3311": [{"5850": True}]},
        {"3311": [{"5850": "1"}]},
        {"3311": [{"5850": [1]}]},
    ],
)
def test_an_unclear_answer_is_no_state(changes):
    assert read_state(lamp(**changes)) is None


def test_other_devices_are_no_lights():
    assert is_light(lamp())
    assert not is_light({"9001": "Remote control", "9019": 1})
    assert not is_light({"9001": "Plug", "9019": 1, "3312": [{"5850": 1}]})
