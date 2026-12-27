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
        ("db_password: " + "blue-horse-7", "password"),
        ("  - password: " + "blue-horse-7  # of the cellar", "password"),
        ("DB_PASSWORD=" + "Blue-Horse-7 # of the cellar", "password"),
        ("export API_KEY=" + "Blue-Horse-7", "password"),
        ("gvh5075_" + "12fe", "sensor name"),
        ("govee_" + "h5075_12fe", "sensor name"),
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
        "gvh5075_ab12",
        "from govee_collector import main",
        "someone@example.invalid",
        "2030-01-01T12:00:00Z",
        "10.0.28000.3231",
        "127.0.0.1",
        "192.168.77.1",
        "/home/tester",
        'password = "invented password"',
        "password = request.password",
        "HCR_MQTT_PASSWORD_FILE=/run/secrets/mqtt",
        "    password: string;",
        "password: string,",
        "db_password: invented-horse-7",
        "password: ${DB_PASSWORD}",
        "password:  # see above",
        '{"time": "2030-01-01T00:00:00Z"}',
        "sha256:" + "0123456789abcdef" * 4,
    ],
)
def test_invented_data_is_allowed(text):
    assert scan.problems_in(text) == []


def test_names_of_types_are_no_passwords():
    line = "    new_password: " + "NewPassword"
    assert scan.problems_in(line, "models.py") == []
    assert scan.problems_in(line, "config.yaml") == [(1, "password")]


# Put together here as well. `~` stands for a password that is not allowed.
@pytest.mark.parametrize(
    "text",
    [
        "db_password: ~",
        "db_password:   ~   # of the cellar",
        "- password: ~",
        '"db_password": ~',
        "'db-password': ~",
        "  - DB_PASSWORD=~",
        '  - "DB_PASSWORD=~"',
        "  - 'API_KEY=~'",
        'environment: ["DB_PASSWORD=~"]',
        "environment: [DB_PASSWORD=~, OTHER=1]",
        "login: {user: alex, password: ~}",
        "login: { password: ~ }",
        "password: !!str ~",
        "password: &main ~",
        "password: |\n  ~",
        "password: >-  # folded\n\n    ~",
        "password:\n  ~",
        "password:  # see the cellar\n  ~",
        "wifi.password: ~",
        "passphrase: ~",
        'password: "~"',
    ],
)
@pytest.mark.parametrize(
    "password",
    ["blue horse seven", "blue(horse)7", "blue,horse;7", "$blue{horse}", "/blue horse 7"],
)
def test_passwords_in_yaml_are_found(text, password):
    if text.count('"') and password.startswith("$"):
        password = password[1:]
    for path in ("compose.yaml", ".github/workflows/ci.yml"):
        found = scan.problems_in(text.replace("~", password), path)
        assert "password" in [kind for _, kind in found]


@pytest.mark.parametrize(
    "text",
    [
        "db_password: invented horse seven",
        "  - DB_PASSWORD=invented horse (seven)",
        "  - DB_PASSWORD=${DB_PASSWORD}",
        "  - DB_PASSWORD=$DB_PASSWORD",
        "  - DB_PASSWORD",
        "secrets: [db_owner_password, db_api_password]",
        "  db_password:\n    file: ./secrets/db_password",
        '  db_password:\n    "file": ./secrets/db_password',
        "  db_password:\n  api_password:\n    file: ./secrets/api",
        "  password:\n    - name: other",
        "password: {file: ./secrets/db}",
        "PASSWORD_FILE: /run/secrets/db_password",
        "password: /run/secrets/db_password",
        "password: ''\nother: something else",
        "password:  # see above\nother: something else",
        "# A password: the script creates it.",
        "description: The password of the user is in the other file",
        "run: |\n  HCR_PASSWORD=$(<../secrets/db)",
        "id-token: write",
    ],
)
def test_other_yaml_is_allowed(text):
    assert scan.problems_in(text, "compose.yaml") == []


def test_prose_is_not_yaml():
    line = "The new password: " + "ask the admin for it"
    assert scan.problems_in(line, "README.md") == []


@pytest.mark.parametrize(
    ("path", "forbidden"),
    [
        ("config.local.yaml", True),
        (".env", True),
        ("secrets/db", True),
        ("photo.jpg", True),
        ("photo.JPG", True),
        ("backup.tar.gz", True),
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
    for name in ("allowed.txt", "holiday-on-the-moon.log", "GVH5075_" + "1234.txt"):
        (tmp_path / name).write_text("mail of someone@" + "mail.com", encoding="utf-8")
    git("add", ".")
    git("commit", "--quiet", "-m", "first")
    git("rm", "--quiet", "-r", ".")
    git("commit", "--quiet", "-m", "second")
    monkeypatch.chdir(tmp_path)
    names = ["refs/heads/fix/sensor-gvh5075_" + "12fe", "refs/heads/fix/sensor"]
    problems, _ = scan.scan("HEAD", names)
    text = "\n".join(problems)
    assert "starts with 'hol': this kind of file must not be in Git" in text
    assert "starts with 'GVH': sensor name" in text
    assert "branch or tag, name with 23 characters that starts with 'fix': sensor name" in text
    assert ":1: email address" in text
    assert sum("branch or tag" in problem for problem in problems) == 1
    assert sum("real email address" in problem for problem in problems) == 2
    # The report is public in GitHub Actions, so it must not repeat what it found.
    for private in ("moon", "1234.txt", "12fe", "someone"):
        assert private not in text
