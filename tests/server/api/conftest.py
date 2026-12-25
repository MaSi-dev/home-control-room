import pytest
from support.browser import ORIGIN, Browser

from home_control_room.server.api.app import create_app


@pytest.fixture
def web_folder(tmp_path):
    """A small web app."""
    folder = tmp_path / "web"
    for name, content in {
        "index.html": "<!doctype html>",
        "sw.js": "// worker",
        "manifest.webmanifest": "{}",
        "icons/icon.svg": "<svg/>",
        "assets/index-abc123.js": "// app",
        ".hidden.txt": "private",
        ".git/config.txt": "private",
        "assets/.map.js": "private",
        "notes.unknown": "private",
    }.items():
        file = folder / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content, encoding="utf-8")
    (tmp_path / "secret.txt").write_text("private", encoding="utf-8")
    (folder / "link.txt").symlink_to(tmp_path / "secret.txt")
    return folder


@pytest.fixture
def api(pool, passwords, web_folder):
    """The running app, for `Browser`."""
    app = create_app(pool, passwords, origins=[ORIGIN], web_folder=web_folder)
    with Browser(app).client:
        yield app


@pytest.fixture
def browser(api):
    return Browser(api)


@pytest.fixture
def admin(api, add_user):
    """Alex, logged in. Has the ID 1."""
    add_user("alex", "admin")
    return Browser(api).log_in("alex")


@pytest.fixture
def resident(api, admin, add_user):
    """Sam, logged in. Has the ID 2."""
    add_user("sam")
    return Browser(api).log_in("sam")
