"""Who may use which endpoint, and requests from other websites."""

import re

import pytest
from support.browser import ORIGIN, Browser, problem

from home_control_room.server.api.access import COOKIE
from home_control_room.server.api.app import ROUTERS, create_api

NOBODY, TEMPORARY, RESIDENT, ADMIN = "nobody", "temporary password", "resident", "admin"
EVERYONE = {NOBODY, TEMPORARY, RESIDENT, ADMIN}
LOGGED_IN = {TEMPORARY, RESIDENT, ADMIN}
USERS = {RESIDENT, ADMIN}

# Every endpoint needs a line here: who may use it, and a request that the rules refuse later
# or that changes nothing. A new endpoint without a line fails the first test.
RULES = {
    ("GET", "/health"): (EVERYONE, None),
    ("POST", "/session"): (EVERYONE, {}),
    ("GET", "/session"): (LOGGED_IN, None),
    ("DELETE", "/session"): (LOGGED_IN, None),
    ("PUT", "/me/password"): (LOGGED_IN, {}),
    ("GET", "/rooms"): (USERS, None),
    ("GET", "/rooms/{room_id}/history"): (USERS, None),
    ("PUT", "/rooms/{room_id}/limits"): ({ADMIN}, {}),
    ("GET", "/tickets"): (USERS, None),
    ("GET", "/tickets/{ticket_id}"): (USERS, None),
    ("PATCH", "/tickets/{ticket_id}"): (USERS, {}),
    ("POST", "/tickets/{ticket_id}/comments"): (USERS, {}),
    ("POST", "/tickets/{ticket_id}/reopen"): (USERS, {}),
    ("GET", "/people"): (USERS, None),
    ("GET", "/users"): ({ADMIN}, None),
    ("POST", "/users"): ({ADMIN}, {}),
    ("PATCH", "/users/{user_id}"): ({ADMIN}, {}),
    ("PUT", "/users/{user_id}/password"): ({ADMIN}, {}),
    ("GET", "/audit-log"): ({ADMIN}, None),
}
CHANGING = [(method, path) for method, path in RULES if method != "GET"]


def endpoints():
    return {
        (method, route.path)
        for router in ROUTERS
        for route in router.routes
        for method in route.methods
    }


def ask(browser, method, path, **options):
    body = RULES[method, path][1]
    address = "/api" + re.sub(r"\{\w+_id\}", "1", path)
    if method == "GET" and "history" in path:
        address += "?range=24h"
    return browser.request(method, address, json=body, **options)


def test_every_endpoint_has_a_rule():
    assert endpoints() == set(RULES)
    # Nothing is added to the app in another way, except for the files of the web app.
    others = [route for route in create_api().routes if getattr(route, "path", None) is not None]
    assert others == []


@pytest.mark.parametrize(("method", "path"), RULES)
def test_only_the_right_people_get_in(api, add_user, owner, method, path):
    add_user("alex", "admin")
    add_user("sam")
    add_user("kim", "admin", must_change_password=True)
    owner.execute("INSERT INTO rooms (name) VALUES ('bathroom')")
    owner.execute(
        "INSERT INTO tickets (room_id, opened_at, counts_from, open_above, close_below, "
        "minutes, highest_humidity) VALUES (1, now(), now(), 65, 60, 30, 70)"
    )
    allowed = RULES[method, path][0]
    refusals = {
        NOBODY: (401, "not_logged_in"),
        TEMPORARY: (403, "password_change_required"),
        RESIDENT: (403, "forbidden"),
    }
    names = {TEMPORARY: "kim", RESIDENT: "sam", ADMIN: "alex"}
    for person in EVERYONE:
        browser = Browser(api)
        if person in names:
            browser.log_in(names[person])
        answer = ask(browser, method, path)
        if person in allowed:
            assert answer.status_code in (200, 204, 422), (person, answer.text)
        else:
            assert problem(answer) == refusals[person], person


@pytest.mark.parametrize(("method", "path"), CHANGING)
@pytest.mark.parametrize(
    "origin",
    [None, "null", "https://other.example", "http://home.example", f"{ORIGIN}.other.example",
     f"{ORIGIN}:8443", f"{ORIGIN}/"],
)  # fmt: skip
def test_requests_from_other_websites_are_refused(admin, method, path, origin):
    answer = ask(admin, method, path, headers={"Origin": origin})
    assert problem(answer) == (403, "csrf")
    assert admin.get("/api/session").status_code == 200


@pytest.mark.parametrize(
    ("method", "path"), [one for one in CHANGING if one != ("POST", "/session")]
)
def test_changes_need_the_token_of_this_session(api, admin, method, path):
    other = Browser(api).log_in("alex")
    for token in (None, "", "wrong", b"\xe4", other.csrf_token, admin.csrf_token + "0"):
        answer = ask(admin, method, path, headers={"X-CSRF-Token": token})
        assert problem(answer) == (403, "csrf"), token
    assert admin.get("/api/session").status_code == 200
    assert ask(admin, method, path).status_code in (200, 204, 422)  # with the right one


@pytest.mark.parametrize(
    "host",
    ["other.example", "home.example:8080", "home.example.other.example", "localhost",
     "192.0.2.5", ""],
)  # fmt: skip
@pytest.mark.parametrize("path", ["/", "/api/health", "/api/session"])
def test_other_host_names_are_refused(admin, host, path):
    assert problem(admin.get(path, headers={"Host": host})) == (400, "bad_request")
    assert admin.get(path, headers={"Host": "HOME.example"}).status_code == 200


def test_two_host_or_origin_headers_are_refused(admin):
    twice = [("Host", "home.example"), ("Host", "other.example")]
    assert problem(admin.client.get("/api/health", headers=twice)) == (400, "bad_request")
    twice = [("Origin", ORIGIN), ("Origin", "https://other.example")]
    twice.append(("X-CSRF-Token", admin.csrf_token))
    assert problem(admin.client.delete("/api/session", headers=twice)) == (403, "csrf")


def test_the_cookie_is_the_only_way_in(api, admin):
    token = admin.client.cookies[COOKIE]
    stranger = Browser(api)
    for headers in ({"Authorization": f"Bearer {token}"}, {"Cookie": f"hcr_session={token}"}):
        assert problem(stranger.get("/api/session", headers=headers)) == (401, "not_logged_in")
    for wrong in ("", "x", token[:-1], token + "x", "ä" * 10):
        cookie = f"{COOKIE}={wrong}".encode("latin-1")
        answer = stranger.get("/api/session", headers={"Cookie": cookie})
        assert problem(answer) == (401, "not_logged_in")


def test_descriptions_of_the_api_are_not_served(admin):
    for path in ("/docs", "/redoc", "/openapi.json", "/api/docs", "/api/openapi.json", "/api"):
        assert problem(admin.get(path)) == (404, "not_found")
