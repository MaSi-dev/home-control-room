import socket
from pathlib import Path

import pytest

from home_control_room.systemd import notify_ready


def test_without_systemd_nothing_happens(monkeypatch):
    monkeypatch.delenv("NOTIFY_SOCKET", raising=False)
    notify_ready()


def test_systemd_is_told(monkeypatch, request):
    # The path of a socket must be short, which pytest's own folders are not.
    path = Path(f"/tmp/hcr-notify-{id(request)}")  # noqa: S108
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as systemd:
        systemd.bind(str(path))
        request.addfinalizer(path.unlink)
        systemd.settimeout(1)
        monkeypatch.setenv("NOTIFY_SOCKET", str(path))
        notify_ready()
        assert systemd.recv(100) == b"READY=1"


def test_address_without_a_file(monkeypatch):
    # Such addresses only exist on Linux. Everywhere else the connection must fail loudly.
    monkeypatch.setenv("NOTIFY_SOCKET", "@hcr-missing")
    with pytest.raises(OSError, match=r"."):
        notify_ready()
