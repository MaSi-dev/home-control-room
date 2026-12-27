"""Headers, limits and errors that are the same for the whole API."""

import json
import logging

import pytest
from support.browser import ORIGIN, Browser, password_of, problem

from home_control_room.server.api.app import create_api, create_app
from home_control_room.server.api.guard import Guard

JSON = {"Content-Type": "application/json"}
HEADERS = {
    "content-security-policy": "default-src 'self'; script-src 'self'; style-src 'self'; "
    "img-src 'self' data:; connect-src 'self'; manifest-src 'self'; worker-src 'self'; "
    "frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'",
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
    "permissions-policy": "camera=(), microphone=(), geolocation=()",
    "cross-origin-opener-policy": "same-origin",
    "cross-origin-resource-policy": "same-origin",
}


def assert_safe(answer):
    assert {name: answer.headers.get(name) for name in HEADERS} == HEADERS
    assert "server" not in answer.headers
    assert "x-powered-by" not in answer.headers


def test_all_kinds_of_answers_have_the_headers(admin, browser, owner):
    answers = {
        200: admin.get("/api/users"),
        404: admin.get("/nothing"),
        400: admin.get("/", headers={"Host": "other.example"}),
        403: admin.delete("/api/session", headers={"Origin": None}),
        422: browser.post("/api/session", {}),
        401: browser.try_login("nobody"),
    }
    for path in ("/", "/sw.js", "/assets/index-abc123.js"):
        assert_safe(admin.get(path))
    etag = admin.get("/").headers["etag"]
    answers[304] = admin.get("/", headers={"If-None-Match": etag})
    for _ in range(5):
        answers[429] = browser.try_login("nobody")
    answers[204] = admin.put("/api/users/1/password", {"password": "invented reset word"})
    admin.log_in("alex", "invented reset word")
    owner.execute("DROP TABLE users CASCADE")
    answers[500] = admin.get("/api/session")
    for status, answer in answers.items():
        assert answer.status_code == status
        assert_safe(answer)
        if status != 304:
            assert answer.headers["cache-control"] == "no-store"
        if status >= 400:
            assert set(answer.json()) == {"error"}


def test_too_large_requests_are_refused(admin, browser):
    body = json.dumps({"username": "x" * 65_536, "password": "x"}).encode()
    for who, method, path in (
        (browser, "POST", "/api/session"),
        (admin, "PUT", "/api/me/password"),
    ):
        for content in (body, iter([body[:40_000], body[40_000:]])):  # the second hides its size
            answer = who.request(method, path, content=content, headers=JSON)
            assert problem(answer) == (400, "bad_request")
            assert answer.json()["error"]["message"] == "The request is too large."
    # Also if nobody reads it.
    parts = [b" " * 65_536, b" "]
    assert problem(admin.request("DELETE", "/api/session", content=iter(parts))) == (
        400,
        "bad_request",
    )
    assert admin.get("/api/session").status_code == 200
    assert admin.request("DELETE", "/api/session", content=iter(parts[:1])).status_code == 204
    for length in ("-1", "x", "1e9"):
        answer = browser.request(
            "POST", "/api/session", content=b"{}", headers={**JSON, "Content-Length": length}
        )
        assert problem(answer) == (400, "bad_request")


@pytest.mark.parametrize(
    ("content", "headers"),
    [
        (b"", JSON),
        (b"{", JSON),
        (b"[]", JSON),
        (b"null", JSON),
        (b"\xff\xfe", JSON),
        (b"[" * 60_000, JSON),
        # A form of another website can only send these types.
        (b'{"username": "alex", "password": "x"}', {"Content-Type": "text/plain"}),
        (b"username=alex", {"Content-Type": "application/x-www-form-urlencoded"}),
        (b'{"username": "alex", "password": "x"}', {}),
    ],
)
def test_only_json_objects_are_accepted(browser, content, headers):
    answer = browser.request("POST", "/api/session", content=content, headers=headers)
    assert problem(answer) == (400, "bad_request")


@pytest.mark.parametrize(
    ("method", "path"),
    [("GET", "/users"), ("GET", "/audit-log"), ("GET", "/health"), ("DELETE", "/session"),
     ("GET", "/rooms/1/history")],
)  # fmt: skip
def test_unknown_parameters_are_named(admin, method, path):
    answer = admin.request(method, f"/api{path}?range=24h&limit=5&Before=3&x=")
    known = {"/audit-log": {"limit"}, "/rooms/1/history": {"range"}}.get(path, set())
    assert problem(answer) == (422, "invalid")
    assert answer.json()["error"]["fields"] == dict.fromkeys(
        {"range", "limit", "Before", "x"} - known, "invalid"
    )
    assert admin.get("/api/session").status_code == 200


def test_unknown_methods_and_paths(admin):
    for method, path in (
        ("DELETE", "/api/users/1"),
        ("PUT", "/api/rooms"),
        ("OPTIONS", "/api/users"),
        ("POST", "/"),
        ("GET", "/api/users/"),
        ("GET", "/api/rooms/1"),
    ):
        assert problem(admin.request(method, path)) == (404, "not_found"), (method, path)


def test_health(browser, owner, pool):
    assert browser.get("/api/health").json() == {"status": "ok"}


def test_without_a_database(passwords, tmp_path):
    from psycopg_pool import ConnectionPool

    pool = ConnectionPool(
        "host=127.0.0.1 port=1", min_size=1, max_size=2, open=False, timeout=0.2,
        reconnect_timeout=1,
    )  # fmt: skip
    app = create_app(pool, passwords, origins=[ORIGIN], cleanup_interval=0.05)
    with Browser(app).client:
        browser = Browser(app)
        assert problem(browser.get("/api/health")) == (503, "unavailable")
        assert problem(browser.try_login("alex")) == (503, "unavailable")
        assert problem(browser.get("/")) == (404, "not_found")


def test_after_a_restart_of_the_database(admin, owner):
    """All connections are gone, and the next requests work again."""
    owner.execute(
        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
        "WHERE usename = 'hcr_api' AND datname = current_database()"
    )
    statuses = [admin.get("/api/rooms").status_code for _ in range(8)]
    assert statuses[-1] == 200
    assert set(statuses) <= {200, 503}


def test_unexpected_errors_tell_nothing(admin, owner, caplog):
    secret = "invented-secret-value"
    owner.execute(
        "CREATE FUNCTION fail() RETURNS trigger LANGUAGE plpgsql AS "
        "$$ BEGIN RAISE EXCEPTION 'text with %', NEW.display_name; END $$"
    )
    owner.execute("CREATE TRIGGER fail BEFORE INSERT ON users FOR EACH ROW EXECUTE FUNCTION fail()")
    body = {"username": "kim", "display_name": secret, "role": "resident", "password": secret}
    answer = admin.post("/api/users", body)
    assert problem(answer) == (500, "unavailable")
    assert secret not in answer.text
    assert "Traceback" not in answer.text
    assert "unexpected error: RaiseException" in caplog.text
    assert "accounts.py" in caplog.text  # where it happened
    assert secret not in caplog.text


def test_logs_and_answers_contain_no_secrets(browser, admin, resident, owner, caplog):
    caplog.set_level(logging.DEBUG)
    caplog.set_level(logging.WARNING, "httpx2")  # the client, which is not part of us
    texts = []

    def remember(answer):
        texts.append(answer.text)

    secrets = [password_of("alex"), "invented typed wrong", "invented first word", "query-secret"]
    remember(browser.try_login("alex", "invented typed wrong"))
    remember(browser.request("POST", "/api/session", content=b'{"password": "invented first word'))
    remember(
        browser.post("/api/session", {"username": "alex", "password": ["invented first word"]})
    )
    remember(admin.get("/api/audit-log?before=query-secret"))
    remember(admin.get("/api/users?token=query-secret"))
    remember(admin.get("/api/audit-log"))
    remember(admin.get("/api/session"))
    hashes = [row[0] for row in owner.execute("SELECT password_hash FROM users").fetchall()]
    tokens = [browser.client.cookies["__Host-hcr_session"] for browser in (admin, resident)]
    for secret in secrets + hashes + tokens + ["192.0.2.1", "$argon2"]:
        assert not any(secret in text for text in texts), secret
        assert secret not in caplog.text


def test_all_answers_come_through_the_guard(pool, passwords):
    assert isinstance(create_app(pool, passwords, origins=[ORIGIN]), Guard)
    assert create_api().state.pool is None
