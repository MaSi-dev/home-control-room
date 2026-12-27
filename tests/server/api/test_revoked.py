"""Someone loses a right while their request is running. Then the request must change nothing."""

import threading
import time
from contextlib import contextmanager

import psycopg
import pytest
from support.browser import Browser, password_of, problem

from home_control_room.server import accounts, sessions
from home_control_room.server.api.app import ROUTERS
from home_control_room.server.database import SCHEMA

NEW = "invented new word"
OPTIONS = f"-c search_path={SCHEMA} -c timezone=UTC"
# One change for each endpoint that changes something. All of them would work.
CHANGES = {
    ("DELETE", "/session"): ("/session", None),
    ("PUT", "/me/password"): (
        "/me/password",
        {"current_password": password_of("alex"), "new_password": NEW},
    ),
    ("POST", "/users"): (
        "/users",
        {"username": "kim", "display_name": "Kim", "role": "admin", "password": NEW},
    ),
    ("PATCH", "/users/{user_id}"): ("/users/2", {"role": "admin"}),
    ("PUT", "/users/{user_id}/password"): ("/users/2/password", {"password": NEW}),
    ("PUT", "/rooms/{room_id}/limits"): (
        "/rooms/1/limits",
        {"open_above": 70, "close_below": 50, "minutes": 45},
    ),
    ("PATCH", "/tickets/{ticket_id}"): ("/tickets/1", {"version": 1, "status": "closed"}),
    ("POST", "/tickets/{ticket_id}/comments"): ("/tickets/1/comments", {"text": "Hello"}),
    # The ticket is open, so this cannot succeed. But the session is checked before.
    ("POST", "/tickets/{ticket_id}/reopen"): (
        "/tickets/1/reopen",
        {"version": 1, "reason": "Still damp"},
    ),
}
FOR_EVERYONE = [("DELETE", "/session"), ("PUT", "/me/password")]
FOR_USERS = [one for one in CHANGES if "tickets" in one[1]]
FOR_ADMINS = [one for one in CHANGES if one not in FOR_EVERYONE + FOR_USERS]

NO_SESSION = (401, "not_logged_in")
LOST_SESSION = {
    "DELETE FROM sessions": NO_SESSION,
    "UPDATE sessions SET created_at = now() - interval '31 days'": NO_SESSION,
    "UPDATE sessions SET last_used_at = now() - interval '8 days'": NO_SESSION,
    # It was still valid when the request began to wait, but no longer when it goes on.
    "UPDATE sessions SET created_at = clock_timestamp() - interval '30 days'": NO_SESSION,
    "UPDATE sessions SET last_used_at = clock_timestamp() - interval '7 days'": NO_SESSION,
}
LOST_RIGHT = {
    "UPDATE users SET active = false": NO_SESSION,
    "UPDATE users SET must_change_password = true": (403, "password_change_required"),
}
LOST_ROLE = {"UPDATE users SET role = 'resident'": (403, "forbidden")}


def test_every_change_is_tested_here():
    routes = [route for router in ROUTERS for route in router.routes]
    endpoints = {(method, route.path) for route in routes for method in route.methods}
    changing = {one for one in endpoints if one[0] != "GET"}
    assert set(CHANGES) == changing - {("POST", "/session")}


@pytest.fixture
def ticket(owner):
    owner.execute("INSERT INTO rooms (name) VALUES ('bathroom')")
    owner.execute(
        "INSERT INTO tickets (room_id, opened_at, counts_from, open_above, close_below, "
        "minutes, highest_humidity) VALUES (1, now(), now(), 65, 60, 30, 70)"
    )


@pytest.fixture
def second(owner, database_url):
    """Another connection of the owner."""
    with psycopg.connect(database_url, autocommit=True, options=OPTIONS) as connection:
        yield connection


def in_background(request):
    """Start a request. The list gets its answer."""
    answers = []
    thread = threading.Thread(target=lambda: answers.append(request()))
    thread.start()
    return thread, answers


def wait_for_the_lock(owner):
    """Wait until a request has passed all checks at its start and wants to save its change."""
    for _ in range(500):
        if owner.execute(
            "SELECT FROM pg_locks JOIN pg_database ON pg_database.oid = database "
            "WHERE locktype = 'advisory' AND NOT granted AND datname = current_database()"
        ).fetchall():
            return
        time.sleep(0.01)
    pytest.fail("the request does not wait for other changes")


def everything(owner):
    return owner.execute(
        "SELECT (SELECT json_agg(u ORDER BY id) FROM users u)::text, "
        "(SELECT json_agg(s ORDER BY token_hash) FROM sessions s)::text, "
        "(SELECT json_agg(d ORDER BY token_hash) FROM known_devices d)::text, "
        "(SELECT json_agg(r) FROM rooms r)::text, (SELECT json_agg(t) FROM tickets t)::text, "
        "(SELECT count(*) FROM ticket_history), (SELECT count(*) FROM audit_log), "
        "(SELECT count(*) FROM login_attempts)"
    ).fetchone()


@pytest.mark.parametrize(
    ("change", "event", "expected"),
    [(change, *item) for change in CHANGES for item in LOST_SESSION.items()]
    + [(change, *item) for change in FOR_USERS + FOR_ADMINS for item in LOST_RIGHT.items()]
    + [(change, *item) for change in FOR_ADMINS for item in LOST_ROLE.items()],
)
def test_a_change_checks_the_session_again(admin, resident, ticket, owner, change, event, expected):
    path, body = CHANGES[change]
    with owner.transaction():
        sessions.lock(owner)
        thread, answers = in_background(lambda: admin.request(change[0], f"/api{path}", json=body))
        wait_for_the_lock(owner)
        owner.execute(event)
        before = everything(owner)
    thread.join()
    assert problem(answers[0]) == expected
    after = everything(owner)
    assert after[:-1] == before[:-1]
    assert after[-1] == 0  # the old password was right, so this was no failed login


# The row that each change waits for, after the lock for all changes. The worker or a second program
# can hold it. The other changes only add something, or delete the own session.
ROWS = {
    ("PUT", "/me/password"): "users WHERE id = 1",
    ("PATCH", "/users/{user_id}"): "users WHERE id = 2",
    ("PUT", "/users/{user_id}/password"): "users WHERE id = 2",
    ("PUT", "/rooms/{room_id}/limits"): "rooms WHERE id = 1",
    ("PATCH", "/tickets/{ticket_id}"): "tickets WHERE id = 1",
    ("POST", "/tickets/{ticket_id}/comments"): "tickets WHERE id = 1",
}


@pytest.mark.parametrize("change", ROWS)
@pytest.mark.parametrize("event", [event for event in LOST_SESSION if "clock_timestamp" in event])
def test_a_session_can_expire_during_the_last_wait(
    admin, resident, ticket, owner, second, change, event
):
    path, body = CHANGES[change]
    with owner.transaction():
        owner.execute(f"SELECT FROM {ROWS[change]} FOR NO KEY UPDATE")
        thread, answers = in_background(lambda: admin.request(change[0], f"/api{path}", json=body))
        for _ in range(500):
            if second.execute(
                "SELECT FROM pg_stat_activity WHERE datname = current_database() "
                "AND wait_event_type = 'Lock'"
            ).fetchall():
                break
            time.sleep(0.01)
        else:
            pytest.fail("the request does not wait for the row")
        second.execute(event)
        before = everything(second)
    thread.join()
    assert problem(answers[0]) == NO_SESSION
    assert everything(owner)[:-1] == before[:-1]


@contextmanager
def paused(passwords, name):
    """Stop a request after its work with a password. Yield two events: it waits, and go on."""
    waiting, go_on = threading.Event(), threading.Event()
    real = getattr(passwords._hasher, name)

    def slow(*arguments):
        result = real(*arguments)
        waiting.set()
        assert go_on.wait(10)
        return result

    setattr(passwords._hasher, name, slow)
    try:
        yield waiting, go_on
    finally:
        go_on.set()
        delattr(passwords._hasher, name)


@pytest.mark.parametrize("change", [("POST", "/users"), ("PUT", "/users/{user_id}/password")])
def test_an_admin_is_reset_while_a_password_is_hashed(api, admin, add_user, passwords, change):
    add_user("sam")
    add_user("robin", "admin")
    robin = Browser(api, "192.0.2.3").log_in("robin")
    path, body = CHANGES[change]
    with paused(passwords, "hash") as (waiting, go_on):
        thread, answers = in_background(lambda: admin.request(change[0], f"/api{path}", json=body))
        assert waiting.wait(5)
        assert robin.patch("/api/users/1", {"role": "resident"}).status_code == 200
        go_on.set()
        thread.join()
    assert problem(answers[0]) == NO_SESSION
    assert [user["username"] for user in robin.get("/api/users").json()["items"]] == [
        "alex", "sam", "robin",
    ]  # fmt: skip
    Browser(api).log_in("sam")  # still with the old password


def failed_logins(owner):
    return owner.execute(
        "SELECT (SELECT count(*) FROM login_attempts), (SELECT count(*) FROM audit_log "
        "WHERE action = 'login.failed' AND target = 'user:2' "
        'AND details = \'{"username": "sam"}\')'
    ).fetchone()


@pytest.mark.parametrize(
    "change", [("PUT", "/api/users/2/password", {"password": NEW}),
               ("PATCH", "/api/users/2", {"active": False})]
)  # fmt: skip
@pytest.mark.parametrize("request_of_sam", ["login", "new password"])
def test_the_old_password_is_checked_during_a_reset(
    api, admin, resident, owner, passwords, change, request_of_sam
):
    """It was right when it was checked, but not at the end. So it is a normal failed login."""

    def ask():
        if request_of_sam == "login":
            return Browser(api, "192.0.2.9").try_login("sam")
        body = {"current_password": password_of("sam"), "new_password": "invented other word"}
        return resident.put("/api/me/password", body)

    with paused(passwords, "verify") as (waiting, go_on):
        thread, answers = in_background(ask)
        assert waiting.wait(5)
        assert admin.request(change[0], change[1], json=change[2]).status_code in (200, 204)
        go_on.set()
        thread.join()
    assert problem(answers[0]) == (401, "wrong_login")
    assert owner.execute("SELECT count(*) FROM sessions WHERE user_id = 2").fetchone() == (0,)
    assert failed_logins(owner) == (1, 1)


def test_a_login_waits_for_a_running_reset(api, admin, resident, owner):
    with owner.transaction():
        sessions.lock(owner)
        thread, answers = in_background(lambda: Browser(api, "192.0.2.9").try_login("sam"))
        wait_for_the_lock(owner)
        owner.execute("UPDATE users SET password_changed_at = clock_timestamp() WHERE id = 2")
        sessions.end_all(owner, 2)
    thread.join()
    assert problem(answers[0]) == (401, "wrong_login")
    assert owner.execute("SELECT count(*) FROM sessions WHERE user_id = 2").fetchone() == (0,)
    assert failed_logins(owner) == (1, 1)


def test_the_command_line_waits_for_a_running_change(resident, app, owner):
    with owner.transaction():
        sessions.lock(owner)
        thread, _ = in_background(lambda: accounts.reset_password_by_command(app, 2, "a hash"))
        wait_for_the_lock(owner)
        assert resident.get("/api/session").status_code == 200
    thread.join()
    assert problem(resident.get("/api/session")) == NO_SESSION
