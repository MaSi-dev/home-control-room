"""The pairing, with a person who types answers and an invented controller."""

import base64
import json
import stat
import subprocess

import pytest
from support.bosch import HOME, ROOMS, replace_controller

from home_control_room.collectors.bosch import dialog, pairing, settings, simulator
from home_control_room.collectors.bosch.simulator import CONTROLLER_ID, PASSWORD, Simulator

NEW = [HOME, "", "y"]  # address, button, the ID is the same


@pytest.fixture(autouse=True)
def accept_this_computer(monkeypatch):
    """The simulator runs here, and not in a home network."""
    for module in (dialog, settings):
        monkeypatch.setattr(module, "is_home_address", lambda address: address == HOME)
    monkeypatch.setattr(dialog, "READ_PAUSE", 0.01)


@pytest.fixture
def pair(controller, tmp_path, certificates, monkeypatch):
    """Return a function that runs the dialog with these answers."""
    folder = tmp_path / "bosch"
    folder.mkdir()

    def pair(*answers, passwords=(PASSWORD,), known=(), other=None):
        answers, passwords = list(answers), list(passwords)
        questions = []

        def answer(question):
            questions.append(question)
            if not answers:
                raise EOFError
            result = answers.pop(0)
            if isinstance(result, type):
                raise result
            return result() if callable(result) else result

        monkeypatch.setattr("builtins.input", answer)
        monkeypatch.setattr("getpass.getpass", lambda question: passwords.pop(0))
        used = other or controller
        dialog.pair(
            folder,
            known,
            pairing_port=used.pairing_port,
            port=used.port,
            root=certificates.root,
        )
        assert not answers
        return questions

    pair.folder = folder
    return pair


def files(folder):
    return sorted(file.name for file in folder.iterdir())


def test_a_new_pairing(controller, pair, capsys):
    questions = pair(*NEW, "", "", "")
    saved = settings.load(pair.folder)
    assert (saved.address, saved.controller_id) == (HOME, CONTROLLER_ID)
    assert saved.rooms == ROOMS
    assert files(pair.folder) == [f"{saved.client}.crt", f"{saved.client}.key", "settings.json"]
    assert questions[-3:] == [
        "  Schlafzimmer [bedroom]: ",
        "  Wohnzimmer [living_room]: ",
        "  Bad [bathroom]: ",
    ]
    shown = capsys.readouterr().out
    assert CONTROLLER_ID in shown
    assert PASSWORD not in shown


def test_what_the_controller_gets(controller, pair):
    pair(*NEW, "", "", "")
    (client,) = controller.clients
    assert client["id"] == client["name"] == settings.load(pair.folder).client
    assert client["id"].startswith("oss_")
    assert client["primaryRole"] == "ROLE_RESTRICTED_CLIENT"
    assert client["certificate"].startswith("-----BEGIN CERTIFICATE-----\rMII")
    assert client["certificate"].endswith("\r-----END CERTIFICATE-----")
    assert "\n" not in client["certificate"]
    (request,) = [request for request in controller.requests if request.path == pairing.CLIENTS]
    assert request.headers["Systempassword"] == base64.b64encode(PASSWORD.encode()).decode()


def test_the_key_and_all_files_are_private(pair):
    pair(*NEW, "", "", "")
    for file in pair.folder.iterdir():
        assert stat.S_IMODE(file.stat().st_mode) == 0o400
    key = next(pair.folder.glob("*.key"))
    text = subprocess.run(  # noqa: S603
        ["openssl", "rsa", "-in", key, "-noout", "-text"],  # noqa: S607
        capture_output=True,
        check=True,
        text=True,
    ).stdout
    assert "2048 bit" in text


def test_the_password_is_saved_nowhere(pair):
    pair(*NEW, "", "", "")
    encoded = base64.b64encode(PASSWORD.encode())
    for file in pair.folder.iterdir():
        assert PASSWORD.encode() not in file.read_bytes()
        assert encoded not in file.read_bytes()


def test_nothing_is_sent_before_the_user_has_compared_the_id(controller, pair):
    with pytest.raises(dialog.Cancelled, match="Nothing was sent"):
        pair(HOME, "", "n", passwords=[])
    assert controller.requests == []
    assert files(pair.folder) == []


def test_only_a_clear_yes_accepts_the_id(controller, pair):
    with pytest.raises(dialog.Cancelled):
        pair(HOME, "", "", passwords=[])
    assert controller.requests == []


@pytest.mark.parametrize("wrong", ["authority", "expired"])
def test_no_password_for_a_controller_that_is_not_trusted(pair, certificates, tmp_path, wrong):
    if wrong == "authority":
        chain = simulator.create_certificates(tmp_path / "wrong")
    else:
        dates = ("200101000000Z", "200102000000Z")
        chain = replace_controller(certificates, "old", f"/CN={CONTROLLER_ID}", dates=dates)
    with Simulator(chain, change_interval=None) as other:
        with pytest.raises(dialog.Cancelled, match="wrong controller"):
            pair(HOME, "", passwords=[], other=other)
        assert other.requests == []
    assert files(pair.folder) == []


def test_no_password_if_the_controller_changes_after_the_check(
    controller, pair, certificates, monkeypatch
):
    """Somebody could take over the address while the user compares the ID."""
    chain = replace_controller(certificates, "thief", "/CN=00-00-5e-00-53-97")
    with Simulator(chain, change_interval=None) as thief:
        register = pairing.register
        monkeypatch.setattr(
            pairing,
            "register",
            lambda *values, **options: register(*values, **{**options, "port": thief.pairing_port}),
        )
        with pytest.raises(dialog.Cancelled, match="not the controller that was paired"):
            pair(*NEW)
        assert thief.requests == []


def test_a_wrong_password_can_be_corrected(controller, pair, capsys):
    pair(*NEW, "", "", "", passwords=["wrong", PASSWORD])
    assert "did not accept this password" in capsys.readouterr().out
    assert len(controller.clients) == 1


def test_a_password_with_other_letters(controller, pair, monkeypatch):
    monkeypatch.setattr(simulator, "PASSWORD", "invented pässword €")
    pair(*NEW, "", "", "", passwords=["invented pässword €"])
    assert len(controller.clients) == 1


def test_too_many_wrong_passwords(controller, pair):
    with pytest.raises(dialog.Cancelled, match="wrong too often"):
        pair(*NEW, passwords=["wrong"] * 3)
    assert files(pair.folder) == []


def test_the_button_was_not_pressed_in_time(controller, pair, capsys):
    controller.button_pressed = False

    def press():
        controller.button_pressed = True
        return ""

    pair(HOME, "", press, "y", "", "", "")
    assert "press the button again" in capsys.readouterr().out


def test_the_time_ends_while_the_user_types(controller, pair, capsys):
    def compare():
        controller.button_pressed = False
        return "y"

    def press():
        controller.button_pressed = True
        return ""

    pair(HOME, "", compare, press, "", "", "")
    assert "time after the button may be over" in capsys.readouterr().out
    assert len(controller.clients) == 1


def test_wrong_addresses_are_asked_again(pair, capsys):
    pair("8.8.8.8", "controller", "", *NEW, "", "", "")
    assert capsys.readouterr().out.count("not an IPv4 address in a home network") == 3


def test_other_names_and_rooms_that_are_left_out(pair):
    pair(*NEW, "guest_room", "-", "bath upstairs")
    assert settings.load(pair.folder).rooms == {"hz_1": "guest_room", "hz_3": "bath upstairs"}


def test_impossible_names_are_asked_again(pair, capsys):
    pair(*NEW, "GVH5075_AB12", "x" * 101, "bedroom", "bedroom", "", "-")
    shown = capsys.readouterr().out
    assert shown.count("This name is not possible") == 3
    assert "you have already used it" in shown
    assert settings.load(pair.folder).rooms == {"hz_1": "bedroom", "hz_2": "living_room"}


def test_at_least_one_room(pair, capsys):
    pair(*NEW, "-", "-", "-", "", "-", "-")
    assert "Choose at least one room" in capsys.readouterr().out
    assert settings.load(pair.folder).rooms == {"hz_1": "bedroom"}


@pytest.mark.parametrize(
    ("name", "known", "expected"),
    [
        ("Schlafzimmer", [], "bedroom"),
        ("Schlafzimmer", ["bedroom", "Schlafzimmer"], "Schlafzimmer"),
        ("Living room", ["living_room"], "living_room"),
        ("Living Room", [], "living_room"),
        ("Küche", ["Kitchen"], "Kitchen"),
        ("Yoga & Sauna", [], "yoga_sauna"),
        ("!!!", [], None),
        ("GVH5075_AB12", [], None),
    ],
)
def test_suggestions(name, known, expected):
    assert dialog._suggestion(name, known) == expected


def test_only_rooms_with_heating_are_offered(controller, pair):
    controller.faults["/smarthome/rooms"] = [
        (
            200,
            [
                {"id": "hz_1", "name": "Bad\x1b[2J\n"},
                {"id": "hz_2"},
                {"id": "hz_8", "name": "Balcony"},
                {"name": "no ID"},
                "no room",
            ],
        )
    ]
    questions = pair(*NEW, "", "attic")
    assert questions[-2] == "  Bad[2J [bad_2j]: "  # it can no longer change the terminal
    assert questions[-1] == "  room without a name [room_without_a_name]: "


def test_the_pairing_survives_if_the_rooms_cannot_be_read(controller, pair):
    controller.faults["/smarthome/rooms"] = [(503, {})] * dialog.READ_ATTEMPTS
    with pytest.raises(dialog.Cancelled, match="Run this command again"):
        pair(*NEW)
    saved = settings.load(pair.folder)
    assert saved.rooms == {}
    pair("", "", "", "", "")  # keep the pairing, the address and the suggestions
    assert settings.load(pair.folder).client == saved.client
    assert settings.load(pair.folder).rooms == ROOMS
    assert len(controller.clients) == 1


def test_the_controller_needs_a_moment_for_a_new_client(controller, pair):
    controller.faults["/smarthome/rooms"] = [(403, {})] * 2
    pair(*NEW, "", "", "")


def test_ctrl_c_while_the_rooms_are_chosen(pair):
    with pytest.raises(dialog.Cancelled):
        pair(*NEW, "", KeyboardInterrupt)
    assert settings.load(pair.folder).rooms == {}


def test_change_the_rooms_without_a_new_pairing(controller, pair):
    pair(*NEW, "", "", "")
    before = settings.load(pair.folder)
    questions = pair("y", "", "guest_room", "", "-", passwords=[])
    after = settings.load(pair.folder)
    assert after.client == before.client
    assert after.rooms == {"hz_1": "guest_room", "hz_2": "living_room"}
    assert questions[1].endswith(f"[{HOME}]: ")
    assert questions[2] == "  Schlafzimmer [bedroom]: "
    assert len(controller.clients) == 1


@pytest.mark.parametrize("answer", ["", KeyboardInterrupt])
def test_whoever_stops_with_the_old_pairing_keeps_the_rooms(pair, answer):
    pair(*NEW, "attic", "", "")
    before = settings.load(pair.folder)
    with pytest.raises(dialog.Cancelled):
        pair("y", "", answer, KeyboardInterrupt, passwords=[])
    assert settings.load(pair.folder) == before


def test_a_new_pairing_without_a_choice_has_no_rooms(controller, pair):
    """After a reset, the controller gives its numbers again, here to other rooms."""
    pair(*NEW, "", "", "")
    rooms = controller.rooms
    rooms[0].name, rooms[1].name = rooms[1].name, rooms[0].name
    with pytest.raises(dialog.Cancelled):
        pair("n", *NEW, KeyboardInterrupt)
    assert settings.load(pair.folder).rooms == {}
    questions = pair("y", "", "", "", "", passwords=[])
    assert questions[2:4] == ["  Wohnzimmer [living_room]: ", "  Schlafzimmer [bedroom]: "]


def test_a_new_pairing_suggests_only_old_names_that_fit(controller, pair):
    pair(*NEW, "attic", "Living Room", "")
    questions = pair("n", *NEW, "", "", "")
    assert questions[-3:-1] == ["  Schlafzimmer [bedroom]: ", "  Wohnzimmer [Living Room]: "]


def test_a_new_pairing_replaces_the_old_key(controller, pair, capsys):
    pair(*NEW, "", "", "")
    old = settings.load(pair.folder)
    pair("n", *NEW, "", "", "")
    new = settings.load(pair.folder)
    assert new.client != old.client
    assert f"Mobile devices: {old.client}" in capsys.readouterr().out
    assert files(pair.folder) == [f"{new.client}.crt", f"{new.client}.key", "settings.json"]


def test_a_new_pairing_that_fails_keeps_the_old_one(controller, pair):
    pair(*NEW, "", "", "")
    before = {file.name: file.read_bytes() for file in pair.folder.iterdir()}
    with pytest.raises(dialog.Cancelled):
        pair("n", *NEW, passwords=["wrong"] * 3)
    assert {file.name: file.read_bytes() for file in pair.folder.iterdir()} == before


def test_the_rooms_of_another_controller_are_not_suggested(pair, certificates):
    pair(*NEW, "attic", "", "")
    chain = replace_controller(certificates, "next", "/CN=00-00-5e-00-53-96")
    with Simulator(chain, change_interval=None) as other:
        questions = pair("n", *NEW, "", "", "", other=other)
    assert questions[-3] == "  Schlafzimmer [bedroom]: "


def test_broken_settings_lead_to_a_new_pairing(pair):
    (pair.folder / "settings.json").write_text("broken")
    pair(*NEW, "", "", "")
    assert json.loads((pair.folder / "settings.json").read_text())["rooms"] == ROOMS


def test_known_rooms_are_shown(pair, capsys):
    pair(*NEW, "", "", "", known=["bedroom", "attic"])
    assert "Rooms until now: bedroom, attic" in capsys.readouterr().out
