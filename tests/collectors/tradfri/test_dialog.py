"""The pairing, with a person who types answers and an invented gateway."""

import stat

import pytest
from support.tradfri import PATIENT, QUICK

from home_control_room.collectors.tradfri import dialog, pairing, settings
from home_control_room.collectors.tradfri.pairing import NEW_KEY
from home_control_room.collectors.tradfri.settings import ChosenLight
from home_control_room.collectors.tradfri.simulator import SECURITY_CODE

HOME = "127.0.0.1"
WRONG = "Wrong1234Example"
KEEP_NAMES = ["living_room", "", "living_room", "", "bedroom", "", "bathroom", ""]
LIGHTS = {
    65537: ChosenLight("living_room", "Ceiling", "Ceiling"),
    65538: ChosenLight("living_room", "Reading lamp", "Reading lamp"),
    65539: ChosenLight("bedroom", "Bedside lamp", "Bedside lamp"),
    65540: ChosenLight("bathroom", "Mirror", "Mirror"),
}


@pytest.fixture(autouse=True)
def accept_this_computer(monkeypatch):
    """The simulator runs here, and not in a home network."""
    for module in (dialog, settings):
        monkeypatch.setattr(module, "is_home_address", lambda address: address == HOME)


@pytest.fixture
def pair(gateway, tmp_path, monkeypatch):
    """Return a function that runs the dialog with these answers."""
    folder = tmp_path / "ikea"
    folder.mkdir()

    def pair(*answers, codes=(SECURITY_CODE,), known=(), times=PATIENT):
        answers, codes = list(answers), list(codes)
        questions = []

        def answer(question):
            questions.append(question)
            if not answers:
                raise EOFError
            result = answers.pop(0)
            if isinstance(result, type):
                raise result
            return result

        monkeypatch.setattr("builtins.input", answer)
        monkeypatch.setattr("getpass.getpass", lambda question: codes.pop(0))
        dialog.pair(folder, known, port=gateway.port, times=times)
        assert not answers
        assert not codes
        return questions

    pair.folder = folder
    return pair


def files(folder):
    return sorted(file.name for file in folder.iterdir())


def test_a_new_pairing(gateway, pair, capsys):
    questions = pair(HOME, *KEEP_NAMES)
    saved = settings.load(pair.folder)
    assert saved.address == HOME
    assert saved.lights == LIGHTS
    assert files(pair.folder) == [f"{saved.identity}.key", "settings.json"]
    assert settings.load_key(pair.folder, saved.identity) == gateway.keys[saved.identity]
    assert questions[1:3] == ["    Room: ", "    Name [Ceiling]: "]
    # No remote control and no plug.
    assert "Invented" not in capsys.readouterr().out


def test_the_files_are_private_and_contain_no_code(pair):
    pair(HOME, *KEEP_NAMES)
    for file in pair.folder.iterdir():
        assert stat.S_IMODE(file.stat().st_mode) == 0o400
        assert SECURITY_CODE not in file.read_text()


def test_each_pairing_has_another_random_name():
    names = {pairing.create_identity() for _ in range(100)}
    assert len(names) == 100
    assert all(settings._IDENTITY.fullmatch(name) for name in names)


def test_a_wrong_code_can_be_corrected(gateway, pair, capsys):
    pair(HOME, *KEEP_NAMES, codes=[WRONG, SECURITY_CODE], times=QUICK)
    assert "did not accept this code. Try again" in capsys.readouterr().out
    assert len(gateway.keys) == 1


def test_a_code_that_cannot_be_right_is_not_tried(gateway, pair, capsys):
    pair(HOME, *KEEP_NAMES, codes=["", "short", f"{SECURITY_CODE}x", f" {SECURITY_CODE} "])
    assert capsys.readouterr().out.count("must have 16 letters and digits") == 3


def test_too_many_wrong_codes(gateway, pair):
    with pytest.raises(dialog.Cancelled, match="did not accept this code"):
        pair(HOME, codes=[WRONG] * 3, times=QUICK)
    assert files(pair.folder) == []
    assert gateway.requests == []


def test_no_gateway_at_this_address(gateway, pair):
    gateway.arriving = lambda packet: []
    with pytest.raises(dialog.Cancelled, match="No connection to the gateway: no answer in time"):
        pair(HOME, codes=[SECURITY_CODE] * 3, times=QUICK)
    assert files(pair.folder) == []


def test_a_name_that_is_taken(gateway, pair, monkeypatch):
    names = iter(["hcr-0000000000000001", "hcr-0000000000000002"])
    gateway.keys["hcr-0000000000000001"] = "of somebody else"
    monkeypatch.setattr(pairing, "create_identity", lambda: next(names))
    pair(HOME, *KEEP_NAMES)
    assert settings.load(pair.folder).identity == "hcr-0000000000000002"
    assert gateway.keys["hcr-0000000000000001"] == "of somebody else"


def test_all_names_are_taken(gateway, pair):
    gateway.faults[NEW_KEY] = [(0x80, b"")] * 9
    with pytest.raises(dialog.Cancelled, match="already knows this name"):
        pair(HOME, codes=[SECURITY_CODE] * 3)


@pytest.mark.parametrize(
    "content", [b"", b"secret", b"[]", b"{}", b'{"9091": 5}', b'{"9091": "x"}', b'{"9091": "a b"}']
)
def test_an_answer_without_a_key(gateway, pair, capsys, content):
    gateway.faults[NEW_KEY] = [(0x41, content)]
    pair(HOME, *KEEP_NAMES, codes=[SECURITY_CODE] * 2)
    shown = capsys.readouterr().out
    assert "it sent no valid key. Try again" in shown
    assert "secret" not in shown


def test_the_gateway_refuses_the_pairing(gateway, pair, capsys):
    gateway.faults[NEW_KEY] = [(0x81, b"")]
    pair(HOME, *KEEP_NAMES, codes=[SECURITY_CODE] * 2)
    assert "it answered with the error 4.01" in capsys.readouterr().out


def test_wrong_addresses_are_asked_again(pair, capsys):
    pair("8.8.8.8", "gateway", "", HOME, *KEEP_NAMES)
    assert capsys.readouterr().out.count("not an IPv4 address in a home network") == 3


def test_other_names_and_lights_that_are_left_out(pair):
    pair(HOME, "attic", "Lamp 1", "-", "attic", "-", "attic", "Lamp 2")
    assert settings.load(pair.folder).lights == {
        65537: ChosenLight("attic", "Lamp 1", "Ceiling"),
        65540: ChosenLight("attic", "Lamp 2", "Mirror"),
    }


def test_impossible_names_are_asked_again(pair, capsys):
    pair(HOME, "", "GVH5075_AB12", "attic", "x" * 101, "Lamp", "attic", "Lamp", "Other", "-", "-")
    shown = capsys.readouterr().out
    assert shown.count("This is not possible") == 4
    assert "this room already has a light with it" in shown


def test_the_same_name_in_two_rooms(gateway, pair):
    gateway.devices[65538]["9001"] = "Ceiling"
    questions = pair(HOME, "attic", "", "bedroom", "", "-", "-")
    assert questions[4] == "    Name [Ceiling]: "
    assert len(settings.load(pair.folder).lights) == 2


def test_an_impossible_or_repeated_name_is_not_suggested(gateway, pair):
    gateway.devices[65537]["9001"] = "00-00-5E-00-53-01"
    gateway.devices[65539]["9001"] = gateway.devices[65538]["9001"]
    questions = pair(HOME, "attic", "Lamp", "attic", "", "attic", "Third", "-")
    assert questions[2] == "    Name: "
    assert questions[4] == "    Name [Reading lamp]: "
    assert questions[6] == "    Name: "


def test_at_least_one_light(pair, capsys):
    pair(HOME, "-", "-", "-", "-", "attic", "", "-", "-", "-")
    assert "Choose at least one light" in capsys.readouterr().out
    assert len(settings.load(pair.folder).lights) == 1


def test_a_name_cannot_change_the_terminal(gateway, pair, capsys):
    gateway.devices[65537]["9001"] = "Lamp\x1b[2J\n"
    gateway.devices[65538]["9001"] = 5
    questions = pair(HOME, "attic", "", "attic", "", "-", "-")
    assert questions[2] == "    Name [Lamp[2J]: "
    assert questions[4] == "    Name [light without a name]: "
    assert "\x1b" not in capsys.readouterr().out


def test_two_lights_with_the_same_name_in_the_gateway(gateway, pair, capsys):
    pair(HOME, *KEEP_NAMES)
    shown = capsys.readouterr().out
    assert "  Ceiling (number 65537)\n" in shown
    assert "Some lights have the same name" not in shown
    gateway.devices[65538]["9001"] = "Ceiling"
    pair("n", HOME, "attic", "Left", "attic", "Right", "-", "-")
    shown = capsys.readouterr().out
    assert "Some lights have the same name in the IKEA app" in shown
    assert "rename one of them in the app for a moment" in shown
    assert "  Ceiling (number 65537)\n" in shown
    assert "  Ceiling (number 65538)\n" in shown


def test_a_gateway_without_lights(gateway, pair):
    gateway.devices = {n: d for n, d in gateway.devices.items() if "3311" not in d}
    with pytest.raises(dialog.Cancelled, match="no lights"):
        pair(HOME)


def test_the_pairing_survives_if_the_lights_cannot_be_read(gateway, pair):
    gateway.faults[("15001",)] = [(0xA0, b"")]
    with pytest.raises(dialog.Cancelled, match="Run this command again"):
        pair(HOME)
    saved = settings.load(pair.folder)
    assert saved.lights == {}
    pair("", "", *KEEP_NAMES, codes=[])  # keep the pairing and the address
    assert settings.load(pair.folder).identity == saved.identity
    assert settings.load(pair.folder).lights == LIGHTS
    assert len(gateway.keys) == 1


def test_ctrl_c_while_the_lights_are_chosen(pair):
    with pytest.raises(dialog.Cancelled):
        pair(HOME, "attic", KeyboardInterrupt)
    assert settings.load(pair.folder).lights == {}


def test_change_the_lights_without_a_new_pairing(gateway, pair):
    pair(HOME, *KEEP_NAMES)
    before = settings.load(pair.folder)
    questions = pair("y", "", "hall", "", "", "", "-", "", "", codes=[])
    after = settings.load(pair.folder)
    assert after.identity == before.identity
    assert after.lights == {
        65537: ChosenLight("hall", "Ceiling", "Ceiling"),
        65538: LIGHTS[65538],
        65540: LIGHTS[65540],
    }
    assert questions[1].endswith(f"[{HOME}]: ")
    assert questions[2] == "    Room [living_room]: "
    assert len(gateway.keys) == 1


def test_a_new_pairing_replaces_the_old_key_and_keeps_the_names(gateway, pair):
    pair(HOME, "attic", "Lamp", *KEEP_NAMES[2:])
    old = settings.load(pair.folder)
    questions = pair("n", *[""] * 9)
    new = settings.load(pair.folder)
    assert new.identity != old.identity
    assert new.lights == old.lights
    assert files(pair.folder) == [f"{new.identity}.key", "settings.json"]
    assert questions[2:4] == ["    Room [attic]: ", "    Name [Lamp]: "]


def give_numbers_again(gateway, *order):
    """Like a gateway that was reset, and then got its lights in another order."""
    gateway.keys.clear()
    numbers = [n for n, device in gateway.devices.items() if "3311" in device]
    lamps = [gateway.devices[number] for number in order]
    gateway.devices |= dict(zip(numbers, lamps, strict=True))


@pytest.mark.parametrize("answers", [[], [""], ["", "", ""], ["hall", "", "attic"]])
def test_a_choice_that_was_cancelled_does_not_bring_back_the_old_one(gateway, pair, answers):
    """Otherwise a light that somebody has left out would be reported under the name of another."""
    pair(HOME, "living_room", "", "-", "-", "-")
    give_numbers_again(gateway, 65539, 65537, 65538, 65540)
    with pytest.raises(dialog.Cancelled):
        pair("n", "", *answers, KeyboardInterrupt)
    saved = settings.load(pair.folder)
    assert saved.lights == {}
    # The new key is not lost, and nothing is suggested any more.
    assert settings.load_key(pair.folder, saved.identity) == gateway.keys[saved.identity]
    questions = pair("y", "", "-", *KEEP_NAMES[:2], "-", "-", codes=[])
    assert questions[2:5] == ["    Room: ", "    Room: ", "    Name [Ceiling]: "]
    assert settings.load(pair.folder).lights == {65538: LIGHTS[65537]}


@pytest.mark.parametrize("answers", [[], [""], ["", "", "hall"], ["-", "-", "-"]])
def test_the_old_choice_stays_if_a_new_one_with_the_same_key_is_cancelled(pair, answers):
    pair(HOME, *KEEP_NAMES)
    before = {file.name: file.read_bytes() for file in pair.folder.iterdir()}
    with pytest.raises(dialog.Cancelled):
        pair("y", "", *answers, KeyboardInterrupt, codes=[])
    assert {file.name: file.read_bytes() for file in pair.folder.iterdir()} == before


def test_the_pairing_without_the_lights_brings_no_old_choice_back(gateway, pair):
    pair(HOME, *KEEP_NAMES)
    gateway.faults[("15001",)] = [(0xA0, b"")]
    with pytest.raises(dialog.Cancelled, match="cannot read the lights"):
        pair("n", "")
    assert settings.load(pair.folder).lights == {}


@pytest.mark.parametrize("keep", [True, False])
def test_enter_never_takes_a_name_from_another_light(gateway, pair, capsys, keep):
    """A number that has another name in the IKEA app now is probably another light."""
    pair(HOME, "living_room", "Big one", "-", *KEEP_NAMES[4:])
    if keep:
        gateway.devices[65537]["9001"] = "New lamp"
    else:
        give_numbers_again(gateway, 65538, 65537, 65539, 65540)
    answers = ["y", ""] if keep else ["n", ""]
    questions = pair(*answers, "", "-", "-", "", "", "", "", codes=[] if keep else [SECURITY_CODE])
    shown = capsys.readouterr().out
    assert "Big one in the room living_room. It may be another light now." in shown
    assert questions[2:4] == ["    Room: "] * 2  # it needs an answer
    assert questions[5] == "    Room [bedroom]: "
    assert ("Check each of them" in shown) == (not keep)
    assert settings.load(pair.folder).lights == {n: LIGHTS[n] for n in (65539, 65540)}


def test_a_name_that_two_lights_have_proves_nothing_after_a_new_pairing(gateway, pair):
    for number in (65537, 65538):
        gateway.devices[number]["9001"] = "Lamp"
    pair(HOME, "attic", "Left", "hall", "Right", *KEEP_NAMES[4:])
    # With the same key, the numbers are still right.
    questions = pair("y", "", *[""] * 8, codes=[])
    assert questions[2:4] == ["    Room [attic]: ", "    Name [Left]: "]
    questions = pair("n", "", "-", "-", *[""] * 4)
    assert questions[2:5] == ["    Room: ", "    Room: ", "    Room [bedroom]: "]
    pair("n", "", "attic", "", *["-"] * 3)
    # Only one of them was used before, and we do not know which one it is now.
    questions = pair("n", "", *["-"] * 3, "hall", "")
    assert questions[2] == "    Room: "


def test_a_new_pairing_that_fails_keeps_the_old_one(pair):
    pair(HOME, *KEEP_NAMES)
    before = {file.name: file.read_bytes() for file in pair.folder.iterdir()}
    with pytest.raises(dialog.Cancelled):
        pair("n", "", codes=[WRONG] * 3, times=QUICK)
    assert {file.name: file.read_bytes() for file in pair.folder.iterdir()} == before


def test_the_gateway_has_forgotten_the_key(gateway, pair):
    pair(HOME, *KEEP_NAMES)
    gateway.keys.clear()
    with pytest.raises(dialog.Cancelled, match="do not keep the old pairing"):
        pair("y", "", codes=[], times=QUICK)
    pair("n", *[""] * 9)
    assert settings.load(pair.folder).lights == LIGHTS


@pytest.mark.parametrize("broken", ["settings", "key"])
def test_broken_files_lead_to_a_new_pairing(pair, broken):
    pair(HOME, *KEEP_NAMES)
    (file,) = pair.folder.glob("*.json" if broken == "settings" else "*.key")
    file.unlink()
    file.write_text("broken")
    pair(HOME, *KEEP_NAMES)
    saved = settings.load(pair.folder)
    assert files(pair.folder) == [f"{saved.identity}.key", "settings.json"]


def test_known_rooms_are_shown(pair, capsys):
    pair(HOME, *KEEP_NAMES, known=["bedroom", "attic"])
    assert "Rooms until now: bedroom, attic" in capsys.readouterr().out
