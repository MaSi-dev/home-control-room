import importlib.util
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
        ("dev_A4_C1_" + "38_00_11_22", "Bluetooth or network address"),
        ("GVH5075_" + "1234", "sensor name"),
        ("someone@" + "mail.com", "email address"),
        ("192.168." + "1.20", "private network address"),
        ("/Users/" + "someone/Code", "home folder"),
        ("ghp_" + "a" * 36, "key or token"),
        ("-----BEGIN " + "PRIVATE KEY-----", "key or token"),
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
        (".env.example", False),
        ("config.example.yaml", False),
        ("web/src/icon.png", False),
    ],
)
def test_private_files_are_found(path, forbidden):
    assert bool(scan.FORBIDDEN_FILES.search(path)) == forbidden
