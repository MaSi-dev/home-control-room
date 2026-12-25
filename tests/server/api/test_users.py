import threading

import pytest
from support.browser import Browser, password_of, problem

NEW = {"username": "Kim.K-1", "display_name": " Kim ", "role": "resident"}
NEW["password"] = "invented first word"


def test_create_user_follows_the_contract(api, admin):
    answer = admin.post("/api/users", NEW)
    assert answer.status_code == 201
    user = answer.json()
    assert user == {
        "id": 2,
        "username": "kim.k-1",
        "display_name": "Kim",
        "role": "resident",
        "active": True,
        "must_change_password": True,
        "created_at": user["created_at"],
        "last_login_at": None,
    }
    assert len(user["created_at"]) == 20
    assert user["created_at"].endswith("Z")
    assert admin.get("/api/users").json()["items"][1] == user
    Browser(api).log_in("kim.k-1", NEW["password"])
    assert problem(admin.post("/api/users", {**NEW, "username": "KIM.K-1"})) == (
        409,
        "username_taken",
    )


@pytest.mark.parametrize(
    ("field", "value", "code"),
    [
        ("username", "ab", "too_short"),
        ("username", "a" * 33, "too_long"),
        ("username", "kim k", "invalid"),
        ("username", "kim\n", "invalid"),
        ("username", "müller", "invalid"),
        ("username", "kim\u212a", "invalid"),
        ("display_name", "  ", "too_short"),
        ("display_name", "a" * 61, "too_long"),
        ("display_name", "Ki\x00m", "invalid"),
        ("display_name", "Ki\nm", "invalid"),
        ("display_name", "\u202emiK", "invalid"),  # written from right to left
        ("role", "owner", "invalid"),
        ("role", None, "invalid"),
        ("password", "a" * 11, "too_short"),
        ("password", "a" * 129, "too_long"),
        ("active", False, "invalid"),
        ("id", 7, "invalid"),
    ],
)
def test_wrong_values_are_named(admin, field, value, code):
    answer = admin.post("/api/users", {**NEW, field: value})
    assert problem(answer) == (422, "invalid")
    assert answer.json()["error"]["fields"] == {field: code}


@pytest.mark.parametrize("name", ["K", "Käthe O'Neil-Ñ", "👨‍👩‍👧 Family", "میلاد", "x" * 60])
def test_normal_names_are_allowed(admin, name):
    assert admin.post("/api/users", {**NEW, "display_name": name}).json()["display_name"] == name


def test_change_user(admin, resident):
    answer = admin.patch("/api/users/2", {"display_name": "Samira"})
    assert answer.json()["display_name"] == "Samira"
    assert resident.get("/api/session").json()["user"]["display_name"] == "Samira"
    assert admin.patch("/api/users/2", {}).json() == answer.json()
    for body, fields in (
        ({"active": None}, {"active": "invalid"}),
        ({"active": "true"}, {"active": "invalid"}),
        ({"username": "other"}, {"username": "invalid"}),
        ({"password_hash": "x"}, {"password_hash": "invalid"}),
    ):
        answer = admin.patch("/api/users/2", body)
        assert problem(answer) == (422, "invalid")
        assert answer.json()["error"]["fields"] == fields


@pytest.mark.parametrize("change", [{"active": False}, {"role": "admin"}])
def test_new_role_or_inactive_ends_the_sessions(admin, resident, change):
    assert admin.patch("/api/users/2", {"active": True, "role": "resident"}).status_code == 200
    assert resident.get("/api/session").status_code == 200  # nothing was different
    assert admin.patch("/api/users/2", change).status_code == 200
    assert problem(resident.get("/api/session")) == (401, "not_logged_in")
    if change == {"active": False}:
        assert problem(resident.try_login("sam")) == (401, "wrong_login")
        assert [one["id"] for one in admin.get("/api/people").json()["items"]] == [1]


def test_reset_password(api, admin, resident):
    new = "invented reset word"
    assert admin.put("/api/users/2/password", {"password": new}).status_code == 204
    assert problem(resident.get("/api/session")) == (401, "not_logged_in")
    answer = Browser(api).try_login("sam", new)
    assert answer.json()["user"]["must_change_password"] is True


@pytest.mark.parametrize("user_id", ["99", "0", "-1", "x", "99999999999999999999999"])
def test_unknown_users(admin, user_id):
    assert problem(admin.patch(f"/api/users/{user_id}", {"active": False})) == (404, "not_found")
    body = {"password": "invented reset word"}
    assert problem(admin.put(f"/api/users/{user_id}/password", body)) == (404, "not_found")


def test_people_are_the_active_users_without_details(admin, resident):
    expected = {"items": [{"id": 1, "display_name": "Alex"}, {"id": 2, "display_name": "Sam"}]}
    assert resident.get("/api/people").json() == expected


@pytest.mark.parametrize("change", [{"active": False}, {"role": "resident"}])
def test_the_last_active_admin_stays(admin, add_user, change):
    add_user("robin", "admin", active=False)
    assert problem(admin.patch("/api/users/1", change)) == (409, "last_admin")
    assert admin.get("/api/users").json()["items"][0]["role"] == "admin"
    assert admin.patch("/api/users/1", {"display_name": "Al"}).status_code == 200


@pytest.mark.parametrize("change", [{"active": False}, {"role": "resident"}])
def test_admins_cannot_all_leave_at_the_same_time(api, add_user, owner, change):
    count = 6
    admins = []
    for number in range(1, count + 1):
        add_user(f"admin{number}", "admin")
        admins.append(Browser(api, f"192.0.2.{number}").log_in(f"admin{number}"))
    barrier = threading.Barrier(count)
    answers = []

    def remove(number):
        # Each one removes the next one, and the last one the first one.
        barrier.wait()
        target = number % count + 1
        answers.append(admins[number - 1].patch(f"/api/users/{target}", change).status_code)

    threads = [threading.Thread(target=remove, args=[n]) for n in range(1, count + 1)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    (left,) = owner.execute("SELECT count(*) FROM users WHERE active AND role = 'admin'").fetchone()
    assert left == count - answers.count(200)
    assert left >= 1
    # Someone who was just removed can no longer remove others.
    assert set(answers) <= {200, 401, 403}


@pytest.mark.parametrize("repeat", range(3))
def test_all_admins_leave_by_themselves_at_the_same_time(api, add_user, owner, repeat):
    count = 5
    admins = []
    for number in range(1, count + 1):
        add_user(f"admin{number}", "admin")
        admins.append(Browser(api, f"192.0.2.{number}").log_in(f"admin{number}"))
    barrier = threading.Barrier(count)
    answers = []

    def leave(number):
        barrier.wait()
        answers.append(admins[number - 1].patch(f"/api/users/{number}", {"active": False}))

    threads = [threading.Thread(target=leave, args=[n]) for n in range(1, count + 1)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(answer.status_code for answer in answers) == [200] * (count - 1) + [409]
    assert owner.execute("SELECT count(*) FROM users WHERE active").fetchone() == (1,)


def test_login_during_a_password_reset_does_not_survive(api, admin, resident, owner, passwords):
    """An admin locks a user while the old password of the user is being checked."""
    entered, may_go_on = threading.Event(), threading.Event()
    real = passwords._hasher.verify

    def slow(password, stored):
        result = real(password, stored)
        entered.set()
        may_go_on.wait(5)
        return result

    passwords._hasher.verify = slow
    try:
        answers = []
        thread = threading.Thread(
            target=lambda: answers.append(Browser(api, "192.0.2.9").try_login("sam"))
        )
        thread.start()
        assert entered.wait(5)
        new = {"password": "invented reset word"}
        assert admin.put("/api/users/2/password", new).status_code == 204
        may_go_on.set()
        thread.join()
    finally:
        del passwords._hasher.verify
    assert problem(answers[0]) == (401, "wrong_login")
    assert password_of("sam") != new["password"]
    assert owner.execute("SELECT count(*) FROM sessions WHERE user_id = 2").fetchone() == (0,)
