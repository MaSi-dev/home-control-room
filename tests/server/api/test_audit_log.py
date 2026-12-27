import pytest
from support.browser import Browser, password_of, problem


def entries(admin, query=""):
    return admin.get(f"/api/audit-log{query}").json()["items"]


def test_everything_that_happens_is_in_the_log(api, admin, resident):
    alex, sam = {"id": 1, "display_name": "Alex"}, {"id": 2, "display_name": "Sam"}
    stranger = Browser(api, "192.0.2.7")
    stranger.try_login("nobody")
    stranger.try_login("sam", "invented but wrong")
    resident.delete("/api/session")
    new = {"username": "kim", "display_name": "Kim", "role": "resident"}
    new["password"] = "invented first word"
    admin.post("/api/users", new)
    admin.patch("/api/users/3", {"role": "admin", "active": False, "display_name": "Kim"})
    admin.patch("/api/users/3", {"active": False})  # changes nothing
    admin.put("/api/users/2/password", {"password": "invented reset word"})
    body = {"current_password": password_of("alex"), "new_password": "invented new words"}
    admin.put("/api/me/password", body)

    found = [(one["actor"], one["action"], one["target"], one["details"]) for one in entries(admin)]
    assert found[::-1] == [
        (None, "user.created", "user:1", {"username": "alex", "role": "admin"}),
        (alex, "login.succeeded", "user:1", {}),
        (None, "user.created", "user:2", {"username": "sam", "role": "resident"}),
        (sam, "login.succeeded", "user:2", {}),
        (None, "login.failed", None, {}),
        (None, "login.failed", "user:2", {"username": "sam"}),
        (sam, "logout", "user:2", {}),
        (alex, "user.created", "user:3", {"username": "kim", "role": "resident"}),
        (alex, "user.changed", "user:3",
         {"username": "kim", "changes": {"role": ["resident", "admin"], "active": [True, False]}}),
        (alex, "password.reset", "user:2", {}),
        (alex, "password.changed", "user:1", {}),
    ]  # fmt: skip


def test_pages(admin, owner):
    owner.execute(
        "INSERT INTO audit_log (action, details) SELECT 'test', '{}' FROM generate_series(1, 120)"
    )
    page = admin.get("/api/audit-log").json()
    assert len(page["items"]) == 50
    seen, before = page["items"], page["next"]
    while before:
        page = admin.get(f"/api/audit-log?limit=30&before={before}").json()
        seen, before = seen + page["items"], page["next"]
    ids = [one["id"] for one in seen]
    assert ids == sorted(ids, reverse=True)
    assert len(ids) == owner.execute("SELECT count(*) FROM audit_log").fetchone()[0]
    # Exactly one full page has no next page.
    assert admin.get(f"/api/audit-log?limit={len(ids)}").json()["next"] is None


@pytest.mark.parametrize(
    ("query", "field"),
    [("limit=0", "limit"), ("limit=201", "limit"), ("limit=x", "limit"), ("before=x", "before"),
     ("before=-1", "before"), ("before=", "before"), ("before=" + "9" * 30, "before")],
)  # fmt: skip
def test_wrong_pages(admin, query, field):
    answer = admin.get(f"/api/audit-log?{query}")
    assert problem(answer) == (422, "invalid")
    assert answer.json()["error"]["fields"] == {field: "invalid"}


@pytest.mark.parametrize(
    "change",
    [
        lambda admin: admin.try_login("sam"),
        lambda admin: admin.try_login("sam", "invented but wrong"),
        lambda admin: admin.delete("/api/session"),
        lambda admin: admin.patch("/api/users/2", {"active": False}),
        lambda admin: admin.put("/api/users/2/password", {"password": "invented reset word"}),
        lambda admin: admin.post(
            "/api/users",
            {"username": "kim", "display_name": "Kim", "role": "admin", "password": "invented one"},
        ),
        lambda admin: admin.put(
            "/api/me/password",
            {"current_password": password_of("alex"), "new_password": "invented new words"},
        ),
        lambda admin: admin.patch("/api/tickets/1", {"version": 1, "status": "closed"}),
        lambda admin: admin.post("/api/tickets/1/comments", {"text": "Hello"}),
        lambda admin: admin.post("/api/tickets/2/reopen", {"version": 1, "reason": "Still damp"}),
        lambda admin: admin.put(
            "/api/rooms/1/limits", {"open_above": 70, "close_below": 50, "minutes": 45}
        ),
    ],
)
def test_nothing_changes_without_an_entry(admin, resident, owner, change):
    def everything():
        return owner.execute(
            "SELECT (SELECT json_agg(u ORDER BY id) FROM users u)::text,"
            "(SELECT json_agg(s ORDER BY token_hash) FROM sessions s)::text,"
            "(SELECT json_agg(d ORDER BY token_hash) FROM known_devices d)::text,"
            "(SELECT json_agg(r) FROM rooms r)::text, (SELECT json_agg(t) FROM tickets t)::text,"
            "(SELECT count(*) FROM ticket_history)"
        ).fetchone()

    owner.execute("INSERT INTO rooms (name) VALUES ('bathroom'), ('bedroom')")
    owner.execute(
        "INSERT INTO tickets (room_id, status, opened_at, counts_from, closed_at, open_above, "
        "close_below, minutes, highest_humidity) VALUES "
        "(1, 'new', now(), now(), NULL, 65, 60, 30, 70), "
        "(2, 'closed', now(), now(), now(), 65, 60, 30, 70)"
    )

    before = everything()
    owner.execute("REVOKE INSERT ON audit_log FROM hcr_api")
    answer = change(admin)
    assert problem(answer) == (500, "unavailable")
    assert everything() == before
