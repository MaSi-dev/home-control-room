import importlib.util
import subprocess
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location("scan", Path(__file__).with_name("scan.py"))
scan = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(scan)


# The examples are put together here, so that the scan does not find this file.
@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("A4:C1:" + "38:00:11:22", "Bluetooth or network address"),
        ("address:A4:C1:" + "38:00:11:22", "Bluetooth or network address"),
        ("dev_A4_C1_" + "38_00_11_22", "Bluetooth or network address"),
        ("GVH5075_" + "1234", "sensor name"),
        ("someone@" + "mail.com", "email address"),
        ("192.168." + "1.20", "private network address"),
        ("It is 10.0." + "0.5.", "private network address"),
        ("/Users/" + "someone/Code", "home folder"),
        ("ghp_" + "a" * 36, "key or token"),
        ("-----BEGIN " + "PRIVATE KEY-----", "key or token"),
        ('password = "' + 'Blue-Horse-7"', "password"),
        ("DB_PASSWORD=" + "Blue-Horse-7", "password"),
        ('{"time": "' + '2026-01-01T00:00:00Z", "room": "attic"}', "real reading"),
    ],
)
def test_private_data_is_found(text, kind):
    assert (2, kind) in scan.problems_in("first line\n" + text)


@pytest.mark.parametrize(
    "text",
    [
        "00:00:5E:00:53:01",
        "GVH5075_AB12",
        "someone@example.invalid",
        "2030-01-01T12:00:00Z",
        "10.0.28000.3231",
        "127.0.0.1",
        "/home/tester",
        'password = "invented password"',
        "password = request.password",
        "HCR_MQTT_PASSWORD_FILE=/run/secrets/mqtt",
        '{"time": "2030-01-01T00:00:00Z"}',
        "sha256:" + "0123456789abcdef" * 4,
    ],
)
def test_invented_data_is_allowed(text):
    assert scan.problems_in(text) == []


@pytest.mark.parametrize(
    ("path", "forbidden"),
    [
        ("config.local.yaml", True),
        (".env", True),
        ("secrets/db", True),
        ("photo.jpg", True),
        ("photo.JPG", True),
        (".env.example", False),
        ("config.example.yaml", False),
        ("web/src/icon.png", False),
    ],
)
def test_private_files_are_found(path, forbidden):
    assert bool(scan.FORBIDDEN_FILES.search(path)) == forbidden


def test_history_is_searched(tmp_path, monkeypatch):
    def git(*arguments):
        options = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        subprocess.run(["git", *options, *arguments], cwd=tmp_path, check=True)  # noqa: S603, S607

    git("init", "--quiet")
    # The same content under an allowed and a forbidden name, and both are deleted later.
    for name in ("allowed.txt", "forbidden.log", "GVH5075_" + "1234.txt"):
        (tmp_path / name).write_text("equal content\n", encoding="utf-8")
    git("add", ".")
    git("commit", "--quiet", "-m", "first")
    git("rm", "--quiet", "-r", ".")
    git("commit", "--quiet", "-m", "second")
    monkeypatch.chdir(tmp_path)
    problems, _ = scan.scan("HEAD")
    assert "forbidden.log: this kind of file must not be in Git" in problems
    assert "a file name that starts with 'GVH': sensor name" in problems
    assert not any("1234" in problem.split(" of commit ")[0] for problem in problems)
    assert sum("real email address" in problem for problem in problems) == 2
