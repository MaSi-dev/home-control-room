import asyncio

import pytest
from starlette.requests import Request
from support.browser import problem

from home_control_room.server.api.web_app import WebApp
from home_control_room.server.errors import Refused


@pytest.mark.parametrize(
    ("path", "kind", "cache"),
    [
        ("/", "text/html; charset=utf-8", "no-cache"),
        ("/index.html", "text/html; charset=utf-8", "no-cache"),
        ("/sw.js", "text/javascript; charset=utf-8", "no-cache"),
        ("/manifest.webmanifest", "application/manifest+json", "no-cache"),
        ("/icons/icon.svg", "image/svg+xml", "no-cache"),
        ("/assets/index-abc123.js", "text/javascript; charset=utf-8",
         "public, max-age=31536000, immutable"),
    ],
)  # fmt: skip
def test_files_have_the_right_headers(browser, path, kind, cache):
    answer = browser.get(path)
    assert answer.status_code == 200
    assert (answer.headers["content-type"], answer.headers["cache-control"]) == (kind, cache)
    head = browser.request("HEAD", path)
    assert (head.status_code, head.headers["content-length"]) == (200, str(len(answer.content)))
    again = browser.get(path, headers={"If-None-Match": answer.headers["etag"]})
    assert (again.status_code, again.content) == (304, b"")
    assert again.headers["cache-control"] == cache


@pytest.mark.parametrize(
    "path",
    [
        "/rooms/1", "/assets", "/assets/", "/index", "/.hidden.txt", "/.git/config.txt",
        "/assets/.map.js", "/notes.unknown", "/link.txt", "/../secret.txt", "/%2e%2e/secret.txt",
        "/assets/..%2f..%2fsecret.txt", "/assets/%2e%2e/index.html",
        "/index.html%00", "/index.html/", "/INDEX.HTML", "/assets\\..\\index.html", "/etc/passwd",
    ],
)  # fmt: skip
def test_nothing_else_is_delivered(browser, path):
    assert problem(browser.get(path)) == (404, "not_found")


def test_paths_that_a_client_would_clean_up(web_folder):
    web_app = WebApp(web_folder)
    for path in ("/../secret.txt", "/assets/../index.html", "//index.html", "index.html", ""):
        request = Request({"type": "http", "path": path, "headers": []})
        with pytest.raises(Refused):
            asyncio.run(web_app.answer(request))


def test_a_missing_folder_is_no_error(tmp_path, caplog):
    for folder in (None, tmp_path / "missing"):
        assert WebApp(folder)._files == {}
    assert "the web app is missing" in caplog.text
