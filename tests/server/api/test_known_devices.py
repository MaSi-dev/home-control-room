"""Wrong passwords of one device must not lock the others. See docs/decisions/0007."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import psycopg
import pytest
from support.browser import ORIGIN, Browser, password_of, problem

from home_control_room.server import accounts, known_devices, sessions
from home_control_room.server.api.access import COOKIE, DEVICE_COOKIE
from home_control_room.server.api.app import create_app

NEW = "invented new words"
WRONG = (401, "wrong_login")
BLOCKED = (429, "too_many_attempts")
NO_PLACE = (503, "unavailable")


def token_of(browser):
    return browser.client.cookies.get(DEVICE_COOKIE)


def with_token(api, token, address="192.0.2.1"):
    """A browser that has only this cookie."""
    browser = Browser(api, address)
    browser.client.cookies.set(DEVICE_COOKIE, token, domain="home.example")
    return browser


def guess(browser, count, username="alex"):
    """Send wrong passwords. Return how many of them were really checked."""
    answers = [problem(browser.try_login(username, f"invented {n}")) for n in range(count)]
    assert set(answers) <= {WRONG, BLOCKED}
    return answers.count(WRONG)


def attack(api):
    """Lock the address that all browsers have here, as behind the port of Docker."""
    attacker = Browser(api)
    for number in range(21):
        answer = attacker.try_login(f"nobody{number}", "invented but wrong")
    assert problem(answer) == BLOCKED


def helps(api, token, username="alex"):
    """Return whether a browser with this cookie can log in during an attack."""
    answer = problem(with_token(api, token).try_login(username, "invented but wrong"))
    assert answer in (WRONG, BLOCKED)
    return answer == WRONG


@pytest.mark.parametrize(
    ("username", "address", "guesses", "checked"),
    [
        ("alex", "192.0.2.1", 20, 5),
        ("alex", "192.0.2.1", 200, 5),
        ("nobody{}", "192.0.2.1", 20, 20),
        ("nobody{}", "192.0.2.1", 50, 20),
        ("nobody{}", "192.0.2.1", 200, 20),
        ("alex", "198.51.100.{}", 50, 50),
        ("alex", "198.51.100.{}", 200, 50),
    ],
)
def test_an_attacker_does_not_lock_a_known_device(api, admin, username, address, guesses, checked):
    admin.delete("/api/session")
    assert checked == sum(
        guess(Browser(api, address.format(number)), 1, username.format(number))
        for number in range(guesses)
    )
    # The attack is large enough to lock everyone else.
    assert problem(Browser(api).try_login("alex")) == BLOCKED
    assert admin.try_login("alex").status_code == 200
    assert guess(admin, 12) == 10  # and it has all of its own tries


def test_a_known_device_locks_only_itself(api, admin, add_user):
    add_user("sam")
    other, watching = Browser(api).log_in("alex"), Browser(api).log_in("alex")
    assert guess(admin, 12) == 10
    answer = admin.try_login("alex")
    assert problem(answer) == BLOCKED
    assert 0 < int(answer.headers["retry-after"]) <= 900
    assert other.try_login("alex").status_code == 200
    # Its failures do not count for anybody else, and everybody else is not known here.
    assert guess(Browser(api), 7) == 5
    assert Browser(api).try_login("sam").status_code == 200
    assert watching.get("/api/session").status_code == 200


def test_the_cookie_of_another_user_does_not_help(api, admin, resident):
    attack(api)
    assert helps(api, token_of(admin), "alex")
    assert helps(api, token_of(resident), "sam")
    assert not helps(api, token_of(resident), "alex")
    assert not helps(api, token_of(admin), "sam")
    assert not helps(api, token_of(admin), "nobody")
    assert not helps(api, "invented")
    assert not helps(api, "")


def test_the_cookie_gives_no_rights(api, admin):
    thief = with_token(api, token_of(admin))
    assert problem(thief.get("/api/session")) == (401, "not_logged_in")
    # Also not in the place of the session.
    cookie = {"Cookie": f"{COOKIE}={token_of(admin)}"}
    assert problem(Browser(api).get("/api/session", headers=cookie)) == (401, "not_logged_in")


def test_two_users_of_one_browser_are_both_known(api, admin, add_user, owner):
    """For example a tablet of the family."""
    add_user("sam")
    token = token_of(admin)
    admin.log_in("sam").log_in("alex")
    assert token_of(admin) == token
    attack(api)
    assert guess(admin, 12, "sam") == 10
    assert admin.try_login("alex").status_code == 200  # each user has an own counter
    # A new password of one of them changes nothing for the other one.
    body = {"current_password": password_of("alex"), "new_password": NEW}
    assert admin.put("/api/me/password", body).status_code == 200
    assert token_of(admin) != token
    assert not helps(api, token, "alex")
    assert known_devices.find(owner, token, 2)


@pytest.mark.parametrize("change", ["new password", "reset", "inactive", "too many"])
def test_a_forgotten_token_never_comes_back(api, admin, add_user, app, owner, change):
    """Also not if it is still valid for another user of the same browser."""
    add_user("sam")
    tablet = Browser(api).log_in("sam").log_in("alex")
    copy, password = token_of(tablet), password_of("alex")
    if change == "new password":
        body = {"current_password": password, "new_password": NEW}
        assert admin.put("/api/me/password", body).status_code == 200
        password = NEW
    elif change == "reset":
        accounts.reset_password_by_command(
            app, 1, app.execute("SELECT password_hash FROM users WHERE id = 1").fetchone()[0]
        )
    elif change == "inactive":
        known_devices.forget_all(app, 1)
    else:
        for _ in range(20):
            known_devices.remember(app, 1, None)
    # The other user was here later, so only the row of this one gets too old.
    owner.execute(
        "UPDATE known_devices SET last_login_at = now() - interval '181 days' "
        "WHERE user_id = 1 AND forgotten"
    )
    known_devices.delete_expired(app)
    assert tablet.try_login("alex", password).status_code == 200
    assert token_of(tablet) != copy
    # The other user joins the new token with the next login, and then both are known again.
    token = token_of(tablet)
    assert token_of(tablet.log_in("sam")) == token
    assert token_of(tablet.log_in("alex", password)) == token
    attack(api)
    assert not helps(api, copy, "alex")
    assert helps(api, copy, "sam")  # nothing changed for the other user
    assert helps(api, token_of(tablet), "alex")


def test_forgotten_rows_are_deleted_when_nobody_can_use_the_token(app, admin, add_user, owner):
    add_user("sam")
    shared = token_of(admin.log_in("sam"))
    known_devices.remember(app, 1, None)
    known_devices.forget_all(app, 1)
    known_devices.delete_expired(app)
    assert owner.execute("SELECT user_id FROM known_devices ORDER BY 1").fetchall() == [(1,), (2,)]
    owner.execute(
        "UPDATE known_devices SET last_login_at = now() - interval '181 days' WHERE user_id = 2"
    )
    known_devices.delete_expired(app)
    assert owner.execute("SELECT count(*) FROM known_devices").fetchone() == (0,)
    assert known_devices.remember(app, 1, shared) != shared


def test_a_login_at_the_last_moment_and_the_cleanup(app, admin, add_user, owner):
    """The token is about to expire for its last user. It is renewed while others are deleted."""
    add_user("sam")
    shared = token_of(admin.log_in("sam"))
    known_devices.forget_all(app, 1)
    owner.execute(
        "UPDATE known_devices SET last_login_at = now() - %s + interval '0.5 s' WHERE user_id = 2",
        [known_devices.MAX_AGE],
    )
    with ThreadPoolExecutor(1) as threads:
        with owner.transaction():
            sessions.lock(owner)  # as each login does
            assert known_devices.remember(owner, 2, shared) == shared
            time.sleep(0.6)
            cleanup = threads.submit(known_devices.delete_expired, app)
            time.sleep(0.2)
        cleanup.result()
    assert known_devices.find(app, shared, 2)
    assert known_devices.remember(app, 1, shared) != shared


def test_nobody_can_choose_a_token(api, admin):
    """Otherwise somebody could prepare a browser and know its token later."""
    for invented in ("invented", token_of(admin)[:-1], ""):
        victim = with_token(api, invented).log_in("alex")
        assert len(token_of(victim)) == 43
        assert token_of(victim) != invented


def test_a_new_login_keeps_the_token_and_starts_the_time_again(api, admin, owner):
    token = token_of(admin)
    owner.execute("UPDATE known_devices SET last_login_at = now() - interval '179 days'")
    answer = admin.try_login("alex")
    assert f"{DEVICE_COOKIE}={token}; " in answer.headers.get_list("set-cookie")[1]
    assert owner.execute(
        "SELECT count(*), max(now() - last_login_at) < '10 s' FROM known_devices"
    ).fetchone() == (1, True)


def test_a_logged_out_browser_stays_known(api, admin):
    token = token_of(admin)
    admin.delete("/api/session")
    attack(api)
    assert token_of(admin) == token
    admin.log_in("alex")


@pytest.mark.parametrize(("age", "expected"), [("179 days", True), ("180 days", False)])
def test_known_devices_expire(api, admin, owner, app, age, expected):
    token = token_of(admin)
    owner.execute("UPDATE known_devices SET last_login_at = now() - %s::interval", [age])
    attack(api)
    assert helps(api, token) is expected
    known_devices.delete_expired(app)
    assert owner.execute("SELECT count(*) FROM known_devices").fetchone() == (int(expected),)


def test_the_server_deletes_what_it_no_longer_needs(pool, passwords, owner, add_user):
    add_user("alex", "admin")
    counts = (
        "SELECT (SELECT count(*) FROM known_devices), (SELECT count(*) FROM sessions), "
        "(SELECT count(*) FROM login_attempts)"
    )
    app = create_app(pool, passwords, origins=[ORIGIN], cleanup_interval=0.05)
    with Browser(app).client:
        Browser(app).log_in("alex")
        guess(Browser(app), 1)
        time.sleep(0.2)
        assert owner.execute(counts).fetchone() == (1, 1, 1)
        owner.execute("UPDATE known_devices SET last_login_at = now() - interval '180 days'")
        owner.execute("UPDATE sessions SET created_at = now() - interval '30 days'")
        owner.execute("UPDATE login_attempts SET attempted_at = now() - interval '15 minutes'")
        wait_until(lambda: owner.execute(counts).fetchone() == (0, 0, 0))


def test_an_expired_token_is_not_used_again(api, admin, owner):
    token = token_of(admin)
    owner.execute("UPDATE known_devices SET last_login_at = now() - interval '181 days'")
    assert token_of(admin.log_in("alex")) != token


def test_new_devices_stay_after_the_clock_was_set_back(app, admin, owner):
    for _ in range(19):
        known_devices.remember(app, 1, None)
    owner.execute("UPDATE known_devices SET last_login_at = last_login_at + interval '3 days'")
    new = [known_devices.remember(app, 1, None) for _ in range(5)]
    assert all(known_devices.find(app, token, 1) for token in new)


@pytest.mark.parametrize("clock", ["0 days", "3 days"], ids=["normal", "was set back"])
def test_the_oldest_of_too_many_devices_is_forgotten(api, admin, resident, app, owner, clock):
    tokens = [token_of(admin)]
    tokens += [known_devices.remember(app, 1, None) for _ in range(19)]
    # The first login is not the oldest one any more.
    known_devices.remember(app, 1, tokens[0])
    owner.execute("UPDATE known_devices SET last_login_at = last_login_at + %s::interval", [clock])
    tokens.append(token_of(Browser(api).log_in("alex")))
    attack(api)
    known = [known_devices.find(app, token, 1) is not None for token in tokens]
    assert known == [True, False] + [True] * 19
    assert helps(api, tokens[0])
    assert not helps(api, tokens[1])
    assert helps(api, tokens[20])
    assert helps(api, token_of(resident), "sam")  # each user has an own limit


def test_a_new_password_keeps_only_this_browser(api, admin, resident):
    other, old = Browser(api).log_in("alex"), token_of(admin)
    attack(api)
    body = {"current_password": password_of("alex"), "new_password": NEW}
    assert admin.put("/api/me/password", body).status_code == 200
    # Also this browser has a new token. So a copy of the old one is worth nothing.
    assert token_of(admin) != old
    assert not helps(api, old)
    assert not helps(api, token_of(other))
    assert admin.try_login("alex", NEW).status_code == 200
    assert helps(api, token_of(resident), "sam")


def test_a_wrong_or_unchanged_password_forgets_nothing(api, admin):
    other, token = Browser(api).log_in("alex"), token_of(admin)
    for current, new in (("invented but wrong", NEW), (password_of("alex"), password_of("alex"))):
        body = {"current_password": current, "new_password": new}
        answer = admin.put("/api/me/password", body)
        assert answer.status_code in (401, 422)
        assert "set-cookie" not in answer.headers
    attack(api)
    assert helps(api, token)
    assert helps(api, token_of(other))


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (lambda admin, app: admin.put("/api/users/2/password", {"password": NEW}), False),
        (lambda admin, app: accounts.reset_password_by_command(app, 2, "a hash"), False),
        (lambda admin, app: admin.patch("/api/users/2", {"active": False}), False),
        # The password is still the same, and nobody has lost anything.
        (lambda admin, app: admin.patch("/api/users/2", {"role": "admin"}), True),
        (lambda admin, app: admin.patch("/api/users/2", {"display_name": "Samu"}), True),
    ],
    ids=["reset", "reset by command", "inactive", "role", "name"],
)
def test_which_changes_by_an_admin_forget_the_devices(api, admin, resident, app, change, expected):
    change(admin, app)
    admin.patch("/api/users/2", {"active": True})
    attack(api)
    assert helps(api, token_of(resident), "sam") is expected
    assert helps(api, token_of(admin))


@pytest.mark.parametrize("has_cookie", [True, False])
def test_an_attacker_does_not_lock_the_change_of_a_password(api, admin, has_cookie):
    """A browser that is logged in is known, also without the cookie, as after an update."""
    if not has_cookie:
        admin.client.cookies.delete(DEVICE_COOKIE)
    attack(api)
    guess(Browser(api), 60)
    body = {"current_password": "invented but wrong", "new_password": NEW}
    for _ in range(9):
        assert problem(admin.put("/api/me/password", body)) == WRONG
    body["current_password"] = password_of("alex")
    assert admin.put("/api/me/password", body).status_code == 200
    assert admin.try_login("alex", NEW).status_code == 200


@pytest.mark.parametrize("has_cookie", [True, False])
def test_the_change_of_a_password_has_a_limit(api, admin, has_cookie):
    other = Browser(api).log_in("alex")
    if not has_cookie:
        admin.client.cookies.delete(DEVICE_COOKIE)
    body = {"current_password": "invented but wrong", "new_password": NEW}
    answers = [problem(admin.put("/api/me/password", body)) for _ in range(12)]
    assert answers == [WRONG] * 10 + [BLOCKED] * 2
    # Without the cookie, or with another one, the session gets no new tries.
    admin.client.cookies.delete(DEVICE_COOKIE)
    assert problem(admin.put("/api/me/password", body)) == BLOCKED
    body["current_password"] = password_of("alex")
    assert other.put("/api/me/password", body).status_code == 200


def test_answers_and_work_say_nothing_about_users_and_cookies(
    api, admin, resident, passwords, monkeypatch
):
    """The same answer, the same questions to the database and one password check each."""
    work = []
    execute, verify = psycopg.Connection.execute, passwords._hasher.verify

    def recorded_execute(self, query, *arguments, **options):
        work.append(query)
        return execute(self, query, *arguments, **options)

    def recorded_verify(password, stored):
        work.append("verify")
        return verify(password, stored)

    monkeypatch.setattr(psycopg.Connection, "execute", recorded_execute)
    monkeypatch.setattr(passwords._hasher, "verify", recorded_verify)
    results = []
    tokens = [token_of(admin), token_of(resident), "invented", None]
    for username in ("alex", "nobody", "not a name"):
        for token in tokens:
            work.clear()
            browser = Browser(api) if token is None else with_token(api, token)
            answer = browser.try_login(username, "invented but wrong")
            assert "set-cookie" not in answer.headers
            results.append((answer.status_code, answer.json(), tuple(work)))
    assert results == [results[0]] * len(results)
    assert results[0][0] == 401
    assert results[0][2].count("verify") == 1


@contextmanager
def slow_checks(passwords):
    """Let all password checks wait. Yield the event that ends this, and the running checks."""
    go_on, running = threading.Event(), []
    real = passwords._hasher.verify

    def slow(*arguments):
        running.append(1)
        assert go_on.wait(20)
        return real(*arguments)

    passwords._hasher.verify = slow
    try:
        yield go_on, running
    finally:
        go_on.set()
        del passwords._hasher.verify


def wait_until(condition):
    end = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < end
        time.sleep(0.01)


@pytest.mark.parametrize(
    ("address", "places"), [("192.0.2.1", 6), ("198.51.100.{}", 10)], ids=["one", "many"]
)
def test_a_flood_leaves_places_for_known_devices(api, admin, passwords, address, places):
    def flood(number):
        browser = Browser(api, address.format(number))
        return problem(browser.try_login(f"nobody{number}", "invented but wrong"))

    with ThreadPoolExecutor(20) as threads, slow_checks(passwords) as (go_on, running):
        answers = [threads.submit(flood, number) for number in range(14)]
        # The others are refused at once, although no check is ready.
        wait_until(lambda: sum(one.done() for one in answers) == 14 - places)
        wait_until(lambda: len(running) == 2)
        login = threads.submit(admin.try_login, "alex")
        wait_until(lambda: passwords._taken[None] == places + 1)
        if places == 6:  # one address does not even take all places for unknown devices
            other = threads.submit(Browser(api, "203.0.113.7").try_login, "alex")
            wait_until(lambda: passwords._taken[None] == places + 2)
        go_on.set()
        assert login.result().status_code == 200
        if places == 6:
            assert other.result().status_code == 200
        codes = [one.result() for one in answers]
    assert sorted(codes) == [WRONG] * places + [NO_PLACE] * (14 - places)


def test_a_known_device_cannot_take_all_places(api, admin, resident, passwords):
    """Also not with the right password, which is never counted."""
    token = token_of(resident)
    with ThreadPoolExecutor(12) as threads, slow_checks(passwords) as (go_on, _):
        flood = [threads.submit(with_token(api, token).try_login, "sam") for _ in range(10)]
        wait_until(lambda: sum(one.done() for one in flood) == 8)
        login = threads.submit(admin.try_login, "alex")
        wait_until(lambda: passwords._taken[None] == 3)
        go_on.set()
        assert login.result().status_code == 200
        assert sorted(one.result().status_code for one in flood) == [200] * 2 + [503] * 8


def test_logins_and_password_changes_of_a_browser_have_two_places_each(api, admin, passwords):
    body = {"current_password": "invented but wrong", "new_password": NEW}
    token, session = token_of(admin), admin.client.cookies.get(COOKIE)

    def change(_):
        browser = with_token(api, token)
        browser.client.cookies.set(COOKIE, session, domain="home.example")
        browser.csrf_token = admin.csrf_token
        return problem(browser.put("/api/me/password", body))

    with ThreadPoolExecutor(8) as threads, slow_checks(passwords) as (go_on, _):
        logins = [threads.submit(guess_once, api, token) for _ in range(4)]
        changes = [threads.submit(change, number) for number in range(4)]
        wait_until(lambda: sum(one.done() for one in logins) == 2)
        wait_until(lambda: sum(one.done() for one in changes) == 2)
        go_on.set()
        for answers in (logins, changes):
            assert sorted(one.result() for one in answers) == [WRONG] * 2 + [NO_PLACE] * 2


def guess_once(api, token):
    return problem(with_token(api, token).try_login("alex", "invented but wrong"))


def test_a_blocked_attempt_does_not_wait(api, admin, passwords):
    attack(api)
    token = token_of(admin)
    guess(with_token(api, token), 10)
    with ThreadPoolExecutor(2) as threads, slow_checks(passwords) as (go_on, running):
        others = [
            threads.submit(Browser(api, f"198.51.100.{n}").try_login, "nobody") for n in range(2)
        ]
        wait_until(lambda: len(running) == 2)
        for browser in (Browser(api), with_token(api, token)):
            assert problem(browser.try_login("alex")) == BLOCKED
        assert not any(one.done() for one in others)
        assert passwords._taken[None] == 2
        go_on.set()


def test_many_tries_of_a_known_device_at_the_same_time(api, admin, passwords, owner):
    """Together with an attacker. Neither of them gets an extra try."""
    checked = []
    real = passwords._hasher.verify
    passwords._hasher.verify = lambda *arguments: checked.append(1) or real(*arguments)
    token = token_of(admin)

    def ask(number):
        browser = with_token(api, token) if number % 2 else Browser(api)
        while True:
            answer = problem(browser.try_login("alex", f"invented {number}"))
            if answer != NO_PLACE:
                return number % 2, answer

    try:
        with ThreadPoolExecutor(12) as threads:
            answers = list(threads.map(ask, range(48)))
    finally:
        del passwords._hasher.verify
    assert answers.count((1, WRONG)) == 10
    assert answers.count((0, WRONG)) == 5
    assert len(checked) == 15
    assert owner.execute("SELECT count(*) FROM login_attempts").fetchone() == (15,)


def test_a_device_is_forgotten_while_its_password_is_checked(api, admin, resident, passwords):
    with ThreadPoolExecutor(1) as threads, slow_checks(passwords) as (go_on, running):
        login = threads.submit(resident.try_login, "sam")
        wait_until(lambda: running)
        admin.put("/api/users/2/password", {"password": NEW})
        go_on.set()
        assert problem(login.result()) == WRONG
    attack(api)
    assert not helps(api, token_of(resident), "sam")
