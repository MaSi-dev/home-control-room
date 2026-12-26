"""The Unix socket between the proxy and the API, with the real web server."""

import tempfile
import threading
import time
from pathlib import Path

import pytest
import uvicorn

from home_control_room.server.api import healthcheck


@pytest.fixture
def socket_path():
    # Not `tmp_path`, because the path of a socket must be short.
    with tempfile.TemporaryDirectory() as folder:
        yield Path(folder, "api.sock")


@pytest.fixture
def requests(socket_path):
    """What the server received."""
    received = []

    async def app(scope, receive, send):
        received.append(scope)
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    server = uvicorn.Server(
        uvicorn.Config(app, uds=str(socket_path), lifespan="off", log_config=None)
    )
    thread = threading.Thread(target=server.run)
    thread.start()
    while not server.started:
        assert thread.is_alive(), "the server did not start, maybe the path is too long"
        time.sleep(0.01)
    yield received
    server.should_exit = True
    thread.join()


@pytest.fixture
def settings(monkeypatch, socket_path):
    monkeypatch.setenv("HCR_API_SOCKET", str(socket_path))
    monkeypatch.setenv("HCR_PUBLIC_ORIGINS", "https://home.example")


def test_the_health_check_uses_the_socket(settings, requests):
    assert healthcheck.main() == 0
    (request,) = requests
    assert request["path"] == "/api/health"
    assert (b"host", b"home.example") in request["headers"]


def test_a_connection_through_the_socket_has_no_address(settings, requests):
    """`access.py` relies on this."""
    healthcheck.main()
    assert requests[0]["client"] is None


def test_the_health_check_fails_without_a_server(settings):
    assert healthcheck.main() == 1
