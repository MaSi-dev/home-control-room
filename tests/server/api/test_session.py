import hashlib
import json
import re
from unittest.mock import Mock

import argon2
import psycopg
import pytest
from support.browser import Browser, password_of, problem

from home_control_room.server import login
from home_control_room.server.api.access import COOKIE, DEVICE_COOKIE


def token_of(browser):
    return browser.client.cookies.get(COOKIE)


def test_login_follows_the_contract(browser, add_user, owner):
    add_user("alex", "admin")
    answer = browser.try_login("ALEX", password_of("alex"))
    assert answer.status_code == 200
    body = answer.json()
    assert body == {
        "user": {
            "id": 1,
            "username": "alex",
            "display_name": "Alex",
            "role": "admin",
            "must_change_password": False,
        },
        "csrf_token": body["csrf_token"],
    }
    cookies = answer.headers.get_list("set-cookie")
    # 30 and 180 days
    for cookie, name, age in zip(
        cookies, (COOKIE, DEVICE_COOKIE), (2_592_000, 15_552_000), strict=True
    ):
        value, *attributes = cookie.split("; ")
        assert re.fullmatch(rf"{name}=[\w-]{{43}}", value)  # 256 bits
        assert {one.lower() for one in attributes} == {
            "httponly", f"max-age={age}", "path=/", "samesite=strict", "secure",
        }  # fmt: skip
    assert browser.get("/api/session").json() == body
    assert owner.execute("SELECT now() - last_login_at < '10 s' FROM users").fetchone() == (True,)


def test_the_database_knows_no_token(admin, owner):
    token = token_of(admin)
    ((stored,),) = owner.execute("SELECT token_hash FROM sessions").fetchall()
    assert stored == hashlib.sha256(token.encode()).digest()
    device_token = admin.client.cookies.get(DEVICE_COOKIE)
    ((stored,),) = owner.execute("SELECT token_hash FROM known_devices").fetchall()
    assert stored == hashlib.sha256(device_token.encode()).digest()
    everything = owner.execute(
        "SELECT (SELECT json_agg(u) FROM users u)::text || (SELECT json_agg(s) FROM sessions s) "
        "|| (SELECT json_agg(a) FROM audit_log a) || (SELECT json_agg(d) FROM known_devices d)"
    ).fetchone()[0]
    tokens = (token, token.encode().hex(), device_token, device_token.encode().hex())
    for secret in (*tokens, admin.csrf_token, password_of("alex")):
        assert secret not in everything


@pytest.mark.parametrize(
    ("username", "password"),
    [
        ("alex", "invented but wrong"),
        ("nobody", password_of("alex")),
        ("robin", password_of("robin")),  # inactive
        ("a\x00b", "x"),
        ("' OR 1=1 --", "x"),
        ("alex ", password_of("alex")),
        ("ale\u212a", "x"),  # becomes a k in lower case
        ("alex", password_of("alex") + "\x00"),
        ("", ""),
    ],
)
def test_all_wrong_logins_look_the_same(browser, add_user, owner, username, password):
    add_user("alex", "admin")
    add_user("robin", active=False)
    answer = browser.post("/api/session", {"username": username, "password": password})
    assert problem(answer) == (401, "wrong_login")
    assert "set-cookie" not in answer.headers
    assert answer.json()["error"]["message"] == "The user name or the password is wrong."
    # They also all count and leave an entry, even the right password of an inactive user.
    assert owner.execute("SELECT count(*) FROM login_attempts").fetchone() == (1,)
    logins = "SELECT action FROM audit_log WHERE action LIKE 'login%'"
    assert owner.execute(logins).fetchall() == [("login.failed",)]


def test_all_wrong_logins_cost_the_same_work(browser, add_user, passwords, monkeypatch):
    """Otherwise the time of the answer shows which users exist."""
    add_user("alex", "admin")
    add_user("robin", active=False)
    checked = []
    argon = passwords._hasher._argon

    class Recorder:
        check_needs_rehash = argon.check_needs_rehash

        def verify(self, stored, password):
            checked.append(argon2.extract_parameters(stored))
            return argon.verify(stored, password)

    monkeypatch.setattr(passwords._hasher, "_argon", Recorder())
    for username in ("nobody", "not a name", "robin", "alex"):
        browser.try_login(username, "invented but wrong")
    assert problem(browser.try_login("robin")) == (401, "wrong_login")
    assert checked == [checked[0]] * 5


def test_headers_cannot_change_the_address_of_the_client(browser):
    for number in range(20):
        forged = {name: f"198.51.100.{number}" for name in ("X-Forwarded-For", "X-Real-IP")}
        forged["Forwarded"] = f"for=198.51.100.{number}"
        body = {"username": f"nobody{number}", "password": "invented but wrong"}
        assert browser.post("/api/session", body, headers=forged).status_code == 401
    assert problem(browser.try_login("somebody")) == (429, "too_many_attempts")


def guess(browser, count, address=None):
    """Try wrong passwords for different names, and return the last status."""
    headers = {"X-Forwarded-For": address} if address else {}
    for number in range(count):
        body = {"username": f"nobody{number}", "password": "invented but wrong"}
        status = browser.post("/api/session", body, headers=headers).status_code
    return status


def test_the_proxy_says_the_address_of_the_client(api, add_user):
    """A connection through the Unix socket has no address of its own."""
    add_user("alex", "admin")
    proxy = Browser(api, address=None)
    assert guess(proxy, 20, "192.0.2.7") == 401
    assert guess(proxy, 1, "192.0.2.7") == 429
    # This device cannot block the others.
    body = {"username": "alex", "password": password_of("alex")}
    answer = proxy.post("/api/session", body, headers={"X-Forwarded-For": "192.0.2.8"})
    assert answer.status_code == 200


def test_without_a_clear_address_all_clients_share_one_counter(api):
    proxy = Browser(api, address=None)
    assert guess(proxy, 10) == 401
    assert guess(proxy, 10, "192.0.2.1, 192.0.2.2") == 401
    assert guess(proxy, 1, "not an address") == 429
    assert guess(proxy, 1) == 429


def test_a_new_login_replaces_the_session_of_this_browser(api, admin, owner):
    first = token_of(admin)
    other = Browser(api).log_in("alex")
    answer = admin.try_login("alex")
    names = [one.partition("=")[0] for one in answer.headers.get_list("set-cookie")]
    assert names == [COOKIE, DEVICE_COOKIE]  # so the old session is not deleted there
    assert token_of(admin) != first
    assert owner.execute("SELECT count(*) FROM sessions").fetchone() == (2,)
    assert other.get("/api/session").status_code == 200


def log_in_after(browser, api, body, *, status, code, **options):
    """Alex is logged in and somebody else tries to log in. Then nobody is logged in."""
    cookie = f"{COOKIE}={token_of(browser)}"
    answer = browser.post("/api/session", body, **options)
    assert problem(answer) == (status, code)
    assert re.search(rf'^{COOKIE}="?"?;.*Max-Age=0', answer.headers["set-cookie"])
    assert "Secure" in answer.headers["set-cookie"]  # or the browser ignores it
    assert token_of(browser) is None
    old = Browser(api).get("/api/session", headers={"Cookie": cookie})
    assert problem(old) == (401, "not_logged_in")


@pytest.mark.parametrize(
    ("username", "password", "status", "code"),
    [
        ("sam", "invented but wrong", 401, "wrong_login"),
        ("alex", "invented but wrong", 401, "wrong_login"),  # also the same person
        ("nobody", "invented but wrong", 401, "wrong_login"),
        ("sam", "x" * 1001, 422, "invalid"),
    ],
)
def test_a_login_that_fails_ends_the_session(
    api, admin, resident, owner, username, password, status, code
):
    (last,) = owner.execute("SELECT max(id) FROM audit_log").fetchone()
    body = {"username": username, "password": password}
    log_in_after(admin, api, body, status=status, code=code)
    assert resident.get("/api/session").status_code == 200  # only the one of this browser
    entries = owner.execute(
        "SELECT actor_id, action FROM audit_log WHERE id > %s ORDER BY id", [last]
    ).fetchall()
    assert entries == [(1, "logout"), (None, "login.failed")][: 1 if status == 422 else 2]


def test_a_login_that_is_not_checked_ends_the_session(api, admin, monkeypatch):
    log_in_after(admin, api, None, status=400, code="bad_request")
    admin.log_in("alex")
    large = {"username": "sam", "password": "x" * 65_536}
    log_in_after(admin, api, large, status=400, code="bad_request")
    admin.log_in("alex")
    for _ in range(5):
        Browser(api).try_login("sam")
    log_in_after(
        admin, api, {"username": "sam", "password": "x"}, status=429, code="too_many_attempts"
    )
    admin.log_in("alex")

    for error, status in ((psycopg.OperationalError, 503), (ValueError, 500)):
        with monkeypatch.context() as patch:
            patch.setattr(login, "_check", Mock(side_effect=error))
            log_in_after(
                admin, api, {"username": "x", "password": "x"}, status=status, code="unavailable"
            )
        admin.log_in("alex")


@pytest.mark.parametrize(("error", "status"), [(psycopg.OperationalError, 503), (ValueError, 500)])
def test_a_login_that_cannot_end_the_session_removes_the_cookie(admin, monkeypatch, error, status):
    monkeypatch.setattr(login, "end_session", Mock(side_effect=error))
    answer = admin.try_login("alex")
    assert problem(answer) == (status, "unavailable")
    assert token_of(admin) is None


def test_other_websites_cannot_end_a_session(admin):
    body = {"username": "alex", "password": "invented but wrong"}
    answer = admin.post("/api/session", body, headers={"Origin": "https://other.example"})
    assert problem(answer) == (403, "csrf")
    assert "set-cookie" not in answer.headers
    assert admin.get("/api/session").status_code == 200


def test_logout_ends_the_session_on_the_server(api, admin):
    token = token_of(admin)
    answer = admin.delete("/api/session")
    assert (answer.status_code, answer.content) == (204, b"")
    assert re.search(rf'{COOKIE}="?"?;.*Max-Age=0', answer.headers["set-cookie"])
    assert "Secure" in answer.headers["set-cookie"]  # or the browser ignores it
    assert DEVICE_COOKIE not in answer.headers["set-cookie"]
    assert admin.client.cookies.get(DEVICE_COOKIE)
    assert token_of(admin) is None
    thief = Browser(api)
    answer = thief.get("/api/session", headers={"Cookie": f"{COOKIE}={token}"})
    assert problem(answer) == (401, "not_logged_in")


@pytest.mark.parametrize(
    ("created", "used", "alive"),
    [
        ("29 days 23 hours", "11 minutes", True),
        ("30 days 1 minute", "1 minute", False),
        ("8 days", "6 days 23 hours", True),
        ("8 days", "7 days 1 minute", False),
    ],
)
def test_sessions_end_after_30_days_or_7_days_without_use(admin, owner, created, used, alive):
    owner.execute(
        "UPDATE sessions SET created_at = now() - %s::interval, "
        "last_used_at = now() - %s::interval",
        [created, used],
    )
    status = admin.get("/api/session").status_code
    assert status == (200 if alive else 401)
    if alive:
        # Using it starts the 7 days again, but not the 30 days.
        assert owner.execute(
            "SELECT now() - last_used_at < '5 s', now() - created_at > '7 days' FROM sessions"
        ).fetchone() == (True, True)


def test_the_session_of_an_inactive_user_is_not_valid(admin, owner):
    """Normally it is deleted. This is the second line of defence."""
    owner.execute("UPDATE users SET active = false")
    assert problem(admin.get("/api/session")) == (401, "not_logged_in")


def test_the_last_use_is_not_written_with_every_request(admin, owner):
    owner.execute("UPDATE sessions SET last_used_at = now() - interval '9 minutes'")
    admin.get("/api/session")
    (is_old,) = owner.execute("SELECT now() - last_used_at > '8 min' FROM sessions").fetchone()
    assert is_old


def test_new_password_ends_all_other_sessions(api, admin, owner):
    other = Browser(api).log_in("alex")
    old_token, old_csrf = token_of(admin), admin.csrf_token
    new = "invented new words"
    answer = admin.put(
        "/api/me/password", {"current_password": password_of("alex"), "new_password": new}
    )
    assert answer.status_code == 200
    assert token_of(admin) != old_token
    assert admin.csrf_token != old_csrf
    assert admin.get("/api/users").status_code == 200
    assert problem(other.get("/api/session")) == (401, "not_logged_in")
    assert owner.execute("SELECT count(*) FROM sessions").fetchone() == (1,)
    assert problem(Browser(api).try_login("alex")) == (401, "wrong_login")
    Browser(api).log_in("alex", new)


def test_temporary_password_must_be_changed_first(api, add_user):
    add_user("kim", must_change_password=True)
    kim = Browser(api)
    assert kim.try_login("kim").json()["user"]["must_change_password"] is True
    assert problem(kim.get("/api/rooms")) == (403, "password_change_required")
    answer = kim.put(
        "/api/me/password",
        {"current_password": password_of("kim"), "new_password": "invented new words"},
    )
    assert answer.json()["user"]["must_change_password"] is False
    assert kim.get("/api/rooms").status_code == 200


def test_the_new_password_must_be_another_one(api, add_user, owner):
    """Otherwise a temporary password that an admin knows could stay."""
    add_user("kim", must_change_password=True)
    kim = Browser(api).log_in("kim")
    body = {"current_password": password_of("kim"), "new_password": password_of("kim")}
    answer = kim.put("/api/me/password", body)
    assert problem(answer) == (422, "invalid")
    assert answer.json()["error"]["fields"] == dict.fromkeys(["new_password"], "invalid")
    assert kim.get("/api/session").json()["user"]["must_change_password"] is True
    assert owner.execute("SELECT count(*) FROM login_attempts").fetchone() == (0,)
    # Whoever does not know the password does not learn it from the answer.
    body = dict.fromkeys(body, "invented but wrong")
    assert problem(kim.put("/api/me/password", body)) == (401, "wrong_login")


def test_wrong_current_password_changes_nothing_and_counts(admin):
    body = {"current_password": "invented but wrong", "new_password": "invented new words"}
    for _ in range(10):
        assert problem(admin.put("/api/me/password", body)) == (401, "wrong_login")
    body["current_password"] = password_of("alex")
    assert problem(admin.put("/api/me/password", body)) == (429, "too_many_attempts")
    assert admin.get("/api/session").status_code == 200


@pytest.mark.parametrize(
    ("password", "code"),
    [("a" * 11, "too_short"), ("ü" * 129, "too_long"), (None, "invalid"), (123456789012, "invalid"),
     ("\ud800" * 12, "invalid")],
)  # fmt: skip
def test_rules_for_new_passwords(admin, password, code):
    # As text, because the client refuses to send half of a character.
    body = json.dumps({"current_password": password_of("alex"), "new_password": password})
    answer = admin.request(
        "PUT", "/api/me/password", content=body, headers={"Content-Type": "application/json"}
    )
    assert problem(answer) == (422, "invalid")
    assert answer.json()["error"]["fields"] == {"new_password": code}


@pytest.mark.parametrize("password", ["😀" * 12, "ü" * 128, " " * 11 + "x"])
def test_allowed_passwords_work_exactly_as_typed(api, admin, password):
    body = {"current_password": password_of("alex"), "new_password": password}
    assert admin.put("/api/me/password", body).status_code == 200
    Browser(api).log_in("alex", password)


@pytest.mark.parametrize(
    ("body", "fields"),
    [
        ({"username": "alex"}, [("password", "required")]),
        ({}, [("password", "required"), ("username", "required")]),
        ({"username": "x", "password": "x", "admin": True}, [("admin", "invalid")]),
        (
            {"username": 5, "password": "x" * 1001},
            [("password", "too_long"), ("username", "invalid")],
        ),
    ],
)
def test_wrong_fields_are_named(browser, body, fields):
    answer = browser.post("/api/session", body)
    assert problem(answer) == (422, "invalid")
    assert sorted(answer.json()["error"]["fields"].items()) == fields
